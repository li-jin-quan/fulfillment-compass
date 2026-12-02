"""
agent 驱动：建上下文 -> 循环（模型或本地规划选下一步 -> 校验 -> 执行工具 -> 记轨迹）-> 出卡。

事件（页面实时显示, 也存进 ctx.events 以便断线后取回）:
  start       运行开始: 引擎、知识库版本、脱敏统计、注入提示、本地原文的敏感片段位置
  thought     模型的简短思考（模型模式才有）
  tool_call   调了哪个工具、参数
  tool_result 工具结果: label（一句话）、view（模型看到的全部）、local（只给内部账号）
  replan      因告警或复核失败而改计划
  ask         追问用户（运行暂停, 等 /api/agent/answer）
  egress      一次出站: 去哪、多少字节、脱敏了几处、是否被拦截、实际发出的新增内容
  fallback    切到本地规划
  final       决策卡
  error       出错
"""
import re
import threading
import time

from src.privacy import egress, injection, pii, safe_fields
from src.knowledge import private_store
from src import llm_client
from . import planner_llm, planner_local, policy, render, tools
from .context import MAX_REJECTS, RunContext

# 独立数字: 前后不挨字母/数字/下划线/小数点, 也不在占位符方括号里
_FILE_NUM = re.compile(r"(?<![\w.\[［])\d+(?:[.,]\d+)*(?![\w\]］.])")

RUN_TTL = 15 * 60
MAX_RUNS = 500
_runs = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- 登记
def _gc():
    now = time.time()
    with _lock:
        for k in [k for k, c in _runs.items() if now - c.created > RUN_TTL]:
            _runs.pop(k, None)
        if len(_runs) > MAX_RUNS:
            for k in sorted(_runs, key=lambda k: _runs[k].created)[: len(_runs) - MAX_RUNS]:
                _runs.pop(k, None)


def get_run(run_id: str, user: str):
    with _lock:
        ctx = _runs.get(run_id or "")
    if ctx is None or ctx.user != user:
        return None
    return ctx


# ---------------------------------------------------------------- 建上下文
def new_context(profile: dict, user: str, role: str, tier: str = "standard", source: str = "text",
                original_text: str = "", file_text: str = "", file_name: str = "",
                kb=None, gate=None) -> RunContext:
    """kb / gate 可以由调用方先建好（文件导入阶段的出站也要记在同一个出站口上）。"""
    kb = kb or private_store.snapshot()
    gate = gate or egress.EgressGate(secrets=kb.secret_strings(), numeric_secrets=kb.secret_numbers())
    raw_for_model = file_text if source == "file" else original_text
    safe = safe_fields.safe_text(raw_for_model, max_len=400 if source == "file" else 600)
    if source == "file":
        # 表格里的数字常常是单价、金额（表头和数值不在同一格, 金额规则认不出来）: 文件摘录里的独立数字一律遮掉
        safe.text = _FILE_NUM.sub("[NUM]", safe.text)
    inj = injection.detect(raw_for_model)
    ctx = RunContext(user=user, role=role if role in ("internal", "customer") else "customer", tier=tier or "standard",
                     kb=kb, gate=gate, profile=profile, original_text=original_text, safe=safe,
                     source=source, file_name=file_name, injection=inj)
    ctx.engine = "llm" if llm_client.enabled() else "local"
    ctx.model = llm_client.model_name() if ctx.engine == "llm" else ""
    _gc()
    with _lock:
        _runs[ctx.run_id] = ctx
    return ctx


def _spans(text: str) -> list:
    return [{"start": f.start, "end": f.end, "kind": f.kind} for f in pii.scan(text or "")]


# ---------------------------------------------------------------- 事件
class Emitter:
    def __init__(self, ctx):
        self.ctx = ctx
        self.out = []

    def __call__(self, type_, **data):
        ev = {"type": type_, "t": round(self.ctx.elapsed(), 2), **data}
        self.ctx.events.append(ev)
        self.out.append(ev)


def for_role(ev: dict, role: str) -> dict:
    """客户账号看不到 local（本地细节, 可能含底价/承运商/内部备注）。"""
    if role == "internal" or "local" not in ev:
        return ev
    e = dict(ev)
    e.pop("local", None)
    return e


# ---------------------------------------------------------------- 主循环
def drive(ctx: RunContext):
    """生成器: 一边跑一边吐事件。遇到追问就停下（ctx.pending 不为空）。"""
    em = Emitter(ctx)

    def flush():
        while em.out:
            yield for_role(em.out.pop(0), ctx.role)

    if not ctx.events:
        em("start", run_id=ctx.run_id, engine=ctx.engine, model=ctx.model, kb_version=ctx.kb.version,
           source=ctx.source, file_name=ctx.file_name,
           safe_text=(ctx.safe.text if ctx.safe and ctx.source == "text" else ""),
           redactions=(dict(ctx.safe.counts) if ctx.safe and ctx.source == "text" else {}),
           injection=ctx.injection, original=ctx.original_text[:600], spans=_spans(ctx.original_text[:600]),
           shipment=tools.shipment_view(ctx))
        # 运行开始前已经发生的出站（文件导入时的字段识别）也上页面
        for rec in ctx.gate.records[getattr(ctx, "_egress_seen", 0):]:
            em("egress", **planner_llm.record_event(rec, 0))
        ctx._egress_seen = len(ctx.gate.records)
        yield from flush()

    intel_ok = tools.zhihu_client().enabled() or _has_snapshot()
    pending_call = getattr(ctx, "_pending_call", None)
    guard_steps = 0
    while not ctx.done:
        guard_steps += 1
        if guard_steps > 40:
            em("error", message="循环次数异常, 已强制收尾")
            _finish_local(ctx, em)
            break
        # 时长和工具次数上限是给模型规划的; 本地规划每步只要几毫秒, 超了也接着做完（死循环由 guard_steps 兜底）
        reason = ctx.over_budget()
        if reason and ctx.engine == "llm":
            ctx.engine = "local"
            em("fallback", reason=reason + ", 由本地规划收尾")

        if ctx.engine == "llm":
            try:
                calls = planner_llm.next_calls(ctx, em)
            except planner_llm.Fallback as e:
                ctx.engine = "local"
                em("fallback", reason=str(e))
                yield from flush()
                continue
            yield from flush()
            if not calls:
                ctx.llm_failures += 1
                if ctx.llm_failures >= 2:
                    ctx.engine = "local"
                    em("fallback", reason="模型没有按要求调用工具")
                else:
                    planner_llm.nudge(ctx)
                continue
            for call_id, name, args in calls:
                out = _execute(ctx, em, name, args, call_id=call_id)
                yield from flush()
                if out == "pause":
                    ctx._pending_call = (call_id, name)
                    ctx._paused_at = time.time()
                    return
                if ctx.done:
                    break
            continue

        # 本地规划
        action = planner_local.next_action(ctx, intel_available=intel_ok)
        if action is None:
            _finish_local(ctx, em, note="没有可走的渠道")
            yield from flush()
            break
        name, args = action
        out = _execute(ctx, em, name, args)
        yield from flush()
        if out == "pause":
            ctx._paused_at = time.time()
            return
        if name == "submit_decision" and not ctx.done and ctx.rejects >= 1:
            # 本地规划自己的方案被复核退回: 不再循环, 带着复核提示收尾
            _finish_local(ctx, em, note="复核提示: " + "；".join(_last_problems(ctx)))
            yield from flush()
            break
    if ctx.done and ctx.final is None:
        ctx.final = render.build(ctx)
    if ctx.final is not None and not getattr(ctx, "_final_sent", False):
        ctx._final_sent = True
        em("final", card=render.for_role(ctx.final, ctx.role))
    yield from flush()


def _has_snapshot() -> bool:
    import os
    snap = getattr(tools.zhihu_client(), "_snapshot_path", None)
    return bool(snap and os.path.isfile(snap))


def _last_problems(ctx) -> list:
    for ev in reversed(ctx.events):
        if ev["type"] == "tool_result" and ev.get("tool") == "submit_decision":
            return ev.get("view", {}).get("problems", [])
    return []


def _execute(ctx, em, name, args, call_id=None):
    """校验 -> 去重 -> 执行 -> 记轨迹。返回 "pause" / "ok" / "error"。"""
    step = ctx.tool_calls + 1
    if args == "__bad_json__":
        view = {"error": "参数不是合法 JSON"}
        em("tool_call", step=step, tool=str(name), label=tools.LABELS.get(name, str(name)), args={})
        em("tool_result", step=step, tool=str(name), label="参数不是合法 JSON", view=view, ok=False)
        if call_id:
            planner_llm.add_result(ctx, call_id, str(name), view)
        ctx.tool_calls += 1
        return "error"
    clean, err = policy.validate_args(name, args)
    em("tool_call", step=step, tool=str(name), label=tools.LABELS.get(name, str(name)),
       args=clean if clean is not None else {})
    ctx.tool_calls += 1
    if err:
        view = {"error": err}
        em("tool_result", step=step, tool=str(name), label=err, view=view, ok=False)
        if call_id:
            planner_llm.add_result(ctx, call_id, str(name), view)
        return "error"
    key = tools.args_key(name, clean)
    if key in ctx.seen_calls and name not in ("submit_decision",):
        view = {"error": "同样的调用已经做过了, 结果见上文; 请换一步"}
        em("tool_result", step=step, tool=name, label="重复调用, 已跳过", view=view, ok=False)
        if call_id:
            planner_llm.add_result(ctx, call_id, name, view)
        return "error"
    ctx.seen_calls.add(key)
    t0 = time.time()
    try:
        out = tools.run_tool(ctx, name, clean)
    except Exception as e:  # noqa: BLE001  工具异常不能拖垮运行
        _emit_new_egress(ctx, em, step)
        view = {"error": "工具执行出错"}
        em("tool_result", step=step, tool=name, label=f"工具出错: {type(e).__name__}", view=view, ok=False)
        if call_id:
            planner_llm.add_result(ctx, call_id, name, view)
        return "error"
    ms = int((time.time() - t0) * 1000)
    _emit_new_egress(ctx, em, step)
    if out.pause:
        em("ask", step=step, field=ctx.pending["field"], question=ctx.pending["question"],
           options=ctx.pending["options"], ask_id=ctx.pending["ask_id"], run_id=ctx.run_id)
        return "pause"
    em("tool_result", step=step, tool=name, label=out.label, view=out.view, local=out.local, ms=ms,
       ok="error" not in out.view, alerts=out.alerts)
    if out.alerts and name in ("estimate_landed_cost", "shortlist_channels"):
        em("replan", reason="发现 " + "、".join(tools.ALERT_TEXT.get(a, a) for a in out.alerts) + ", 需要重新规划")
    if name == "community_intel" and "COMMUNITY_REPLAN" in out.alerts:
        em("replan", reason="知乎经验调整了渠道时效, 按新时效重新筛渠道")
    if name == "submit_decision" and "REJECTED" in out.alerts:
        em("replan", reason="方案没通过复核, 重新调整")
        if ctx.engine == "llm" and ctx.rejects > MAX_REJECTS:
            ctx.engine = "local"
            em("fallback", reason="模型方案多次未通过复核, 由本地规划收尾")
    if call_id:
        planner_llm.add_result(ctx, call_id, name, out.view)
    if name == "submit_decision" and ctx.submission:
        ctx.done = True
    return "ok"


def _emit_new_egress(ctx, em, step):
    """工具执行期间产生的出站（知乎查询）推到页面的出站审查里。"""
    for rec in ctx.gate.records[getattr(ctx, "_egress_seen", 0):]:
        em("egress", **planner_llm.record_event(rec, step))
    ctx._egress_seen = len(ctx.gate.records)


def _finish_local(ctx, em, note: str = ""):
    """直接用本地决策收尾（不再经过复核循环）。"""
    if not ctx.scored:
        ctx.final = render.build(ctx, failed=note or "没有可走的渠道")
        ctx.done = True
        return
    if ctx.compliance is None:
        tools.check_compliance(ctx, {"hs_code": (ctx.hs_candidates[0]["hs_code"] if ctx.hs_candidates
                                                 else "待人工归类")})
    d = planner_local.decide(ctx)
    sub, problems = policy.verify_submission(ctx, d)
    sub["review_notes"] = problems
    if note:
        sub["review_notes"] = [note] + problems
    ctx.submission = sub
    ctx.done = True


def resume(ctx: RunContext, value: str):
    """用户回答了追问: 解析进真值, 把结果交回给规划器, 继续跑。"""
    # 等用户回答的时间不算进运行时长（运行起点往后挪）
    paused = getattr(ctx, "_paused_at", None)
    if paused:
        ctx.created += max(0.0, time.time() - paused)
        ctx._paused_at = None
    em = Emitter(ctx)
    view = tools.apply_answer(ctx, value)
    em("tool_result", step=ctx.tool_calls, tool="ask_user", label=f"用户已回答（{view.get('status')}）",
       view=view, ok=True)
    pc = getattr(ctx, "_pending_call", None)
    if pc and ctx.engine == "llm":
        planner_llm.add_result(ctx, pc[0], pc[1], view)
    ctx._pending_call = None
    for ev in em.out:
        yield for_role(ev, ctx.role)
    yield from drive(ctx)
