"""
本地规划器：没有模型、模型额度用完、模型出错时接手。

它和模型用同一套工具、产出同一种轨迹, 也会追问、也会因为告警重新规划,
只是"下一步做什么"由这里的规则决定, 而不是模型。看到上下文里已经做过的步骤就跳过,
所以模型跑到一半交接过来也能接着走。
"""
from . import tools
from .context import MAX_ASKS, MAX_INTEL

ASK_ORDER = ("weight_kg", "value_usd")
TOPIC_BY_CATEGORY = {"锂电池": "认证", "耳机": "认证", "充电器": "认证", "化妆品": "认证", "LED灯具": "认证",
                     "玩具": "认证", "家具": "物流时效", "服装": "清关", "鞋靴": "清关"}
SLOW = {"海运专线", "铁路"}


def _asked(ctx, field) -> bool:
    return any(a["field"] == field for a in ctx.asks)


def default_priority(p: dict) -> str:
    if p.get("urgent"):
        return "speed"
    if (p.get("weight_kg") or 0) > 500:
        return "cost"
    return "balanced"


def _alerts_of(ctx, ref):
    return (ctx.landed.get(ref) or {}).get("alerts", [])


def _cheapest_ref(ctx, refs=None):
    pool = refs or list(ctx.scored)
    return min(pool, key=lambda r: ctx.scored[r]["cost_usd"]) if pool else None


def _fastest_ref(ctx):
    return min(ctx.scored, key=lambda r: (ctx.scored[r]["days_max"], ctx.scored[r]["cost_usd"])) if ctx.scored else None


def _slow_refs(ctx):
    return [r for r in ctx.scored if ctx.refs[r]["mode"] in SLOW]


def base_share(p: dict) -> float:
    """不看社区信号时的首批快线比例: 重货快线那段贵, 首批只走 10%; 轻货 30%。"""
    return 0.1 if (p.get("weight_kg") or 0) > 500 else 0.3


def community_sea_days(ctx) -> int:
    """知乎社区共识给海运段加了几天缓冲（查验加严 / 船期延误）。"""
    eff = ctx.community_effect or {}
    return int((eff.get("add_days") or {}).get("海运专线", 0))


def _split_ok(ctx, sp) -> bool:
    p = ctx.profile
    budget, value = p.get("freight_budget_usd"), p.get("value_usd") or 0
    return (not budget or sp["cost_usd"] <= budget) and (not value or sp["cost_usd"] <= value)


def _sl(ctx, priority: str) -> dict:
    """筛渠道的参数; 模型之前给过时效上限的, 本地接手时照样守住。"""
    return {"priority": priority, **({"max_days": ctx.max_days} if ctx.max_days else {})}


def next_action(ctx, intel_available: bool = True):
    p = ctx.profile

    # 1. 关键信息缺失先问（文字输入和文件导入都问; 文件原文不发给模型, 认不出的字段只能问人）
    if len(ctx.asks) < MAX_ASKS:
        for f in ASK_ORDER:
            if f in p.get("inferred_fields", []) and not _asked(ctx, f):
                q, opts = tools.ASK_DEFAULTS[f]
                return "ask_user", {"field": f, "question": q, "options": opts}

    # 2. 归类 -> 合规
    if not ctx.classified:
        return "classify_hs", {}
    if ctx.compliance is None:
        code = ctx.hs_candidates[0]["hs_code"] if ctx.hs_candidates else "待人工归类"
        return "check_compliance", {"hs_code": code}

    # 2b. 知乎社区经验: 放在筛渠道之前, 社区共识（查验加严、船期延误、新资质）能作用到时效和合规上
    if intel_available and ctx.intel_calls == 0 and ctx.intel_calls < MAX_INTEL:
        return "community_intel", {"topic": TOPIC_BY_CATEGORY.get(p.get("category"), "清关")}

    # 3. 按默认优先级筛渠道, 看第一名的到岸成本
    first = ctx.latest_shortlist()
    if first is None:
        return "shortlist_channels", _sl(ctx, default_priority(p))
    if not first["refs"]:
        if not ctx.latest_shortlist("balanced") and first["priority"] != "balanced":
            return "shortlist_channels", _sl(ctx, "balanced")
        return None
    top = ctx.shortlists[0]["refs"][0] if ctx.shortlists[0]["refs"] else first["refs"][0]
    if top not in ctx.landed:
        return "estimate_landed_cost", {"ref": top}

    # 4. 告警 -> 重新规划: 按成本优先再筛一遍, 看最便宜的
    alerts = _alerts_of(ctx, top)
    if alerts and ctx.latest_shortlist("cost") is None:
        return "shortlist_channels", _sl(ctx, "cost")
    cheap = _cheapest_ref(ctx)
    if alerts and cheap and cheap not in ctx.landed:
        return "estimate_landed_cost", {"ref": cheap}

    # 5. 加急又超标, 或者最便宜的也超预算: 试分批（快线先上架, 慢线省钱）
    cheap_over_budget = bool(cheap and p.get("freight_budget_usd")
                             and ctx.scored[cheap]["cost_usd"] > p["freight_budget_usd"])
    if alerts and (p.get("urgent") or cheap_over_budget) and not ctx.splits:
        fast = _fastest_ref(ctx)
        slows = _slow_refs(ctx)
        if fast and slows:
            slow = _cheapest_ref(ctx, slows)
            if ctx.scored[fast]["days_max"] < ctx.scored[slow]["days_max"]:
                share = base_share(p)
                # 知乎社区共识说海运段有查验 / 延误风险: 加急货首批快线多放一档, 保上架（超预算会退回原比例）
                if p.get("urgent") and community_sea_days(ctx) and ctx.refs[slow]["mode"] == "海运专线":
                    share = round(share + 0.1, 2)
                return "evaluate_split", {"fast_ref": fast, "slow_ref": slow, "fast_share": share}
    if len(ctx.splits) == 1 and ctx.splits[0]["fast_share"] > base_share(p) and not _split_ok(ctx, ctx.splits[0]):
        sp = ctx.splits[0]
        return "evaluate_split", {"fast_ref": sp["fast_ref"], "slow_ref": sp["slow_ref"], "fast_share": base_share(p)}

    # 7. 提交
    return "submit_decision", decide(ctx)


def decide(ctx) -> dict:
    """本地规划的最终选择 + 模板化理由（不写金额）。"""
    p = ctx.profile
    first = ctx.shortlists[0]["refs"] if ctx.shortlists else []
    top = first[0] if first else _cheapest_ref(ctx)
    budget = p.get("freight_budget_usd")
    value = p.get("value_usd") or 0
    choice, split, reasons = top, None, []

    def bad(ref):
        c = ctx.scored[ref]["cost_usd"]
        return (budget and c > budget) or (value and c > value)

    # 不加急时, 第一名只要有告警（含"运费超过货值一半"）且有更便宜的可行渠道, 就换成最便宜的
    cheap0 = _cheapest_ref(ctx)
    if top and not p.get("urgent") and _alerts_of(ctx, top) and cheap0 and cheap0 != top and not bad(top):
        choice = cheap0
        reasons.append("第一选择运费占货值比例过高, 改用成本最低的可行渠道")
    elif top and bad(top):
        ok_splits = [s for s in ctx.splits if (not budget or s["cost_usd"] <= budget)
                     and (not value or s["cost_usd"] <= value)]
        cheap = _cheapest_ref(ctx)
        if p.get("urgent") and ok_splits:
            sea_days = community_sea_days(ctx)
            # 社区共识说海运段有风险时, 在预算内的分批里取首批比例最高的; 否则取最省的
            sp = (max(ok_splits, key=lambda s: (s["fast_share"], -s["cost_usd"])) if sea_days
                  else min(ok_splits, key=lambda s: s["cost_usd"]))
            split = {"fast_ref": sp["fast_ref"], "slow_ref": sp["slow_ref"], "fast_share": sp["fast_share"]}
            choice = sp["fast_ref"]
            reasons.append(f"加急但整票走快线{'超预算' if budget else '运费过高'}: "
                           f"{int(sp['fast_share'] * 100)}% 先走快线保上架, 其余走慢线省运费")
            if sea_days and sp["fast_share"] > base_share(p):
                lab = next((x["label"] for x in (ctx.community or {}).get("adopted", [])
                            if (x["effect"].get("add_days") or {}).get("海运专线")), "海运段有风险")
                reasons.append(f"知乎上多人印证近期{lab}: 首批快线从 {int(base_share(p) * 100)}% "
                               f"提到 {int(sp['fast_share'] * 100)}%, 多花一点运费换更稳的上架时间, 仍在预算内")
        elif cheap and cheap != top:
            choice = cheap
            reasons.append(f"第一选择{'超出运费预算' if budget and ctx.scored[top]['cost_usd'] > budget else '运费过高'}, "
                           f"改用成本最低的可行渠道")
    if not reasons and choice:
        ch = ctx.scored[choice]
        reasons.append(f"{ch['id']}: {ch['why']}")
    if p.get("has_battery"):
        reasons.append("带电货只在支持带电的渠道里选")
    hs = ctx.compliance["hs_code"] if ctx.compliance else "待人工归类"
    risks = []
    if ctx.compliance:
        if ctx.compliance.get("inspection_risk") in ("高",):
            risks.append(f"查验风险高: {ctx.compliance.get('risk_note', '')}")
        for h in ctx.shipment_hits:
            risks.append(f"{h.id} {h.public_message}")
    for h in ctx.hits_by.get(ctx.scored[choice]["id"], []) if choice else []:
        risks.append(f"{h.id} {h.public_message}")
    for x in (ctx.community or {}).get("adopted", [])[:2]:
        risks.append(f"{x['label']}（知乎 {x['n']} 个来源印证）")
    actions = []
    if ctx.compliance and ctx.compliance.get("certs"):
        actions.append("出运前备齐: " + "、".join(ctx.compliance["certs"][:4]))
    for a in ((ctx.community_effect or {}).get("actions") or [])[:2]:
        actions.append(a)
    actions.append("从关检系统拉取四类单证核实状态")
    return {"channel_ref": choice, "hs_code": hs, "split": split,
            "reasons": reasons, "risks": risks[:5], "next_actions": actions}
