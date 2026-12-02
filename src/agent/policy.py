"""
agent 的规矩：参数校验、最终复核、理由清洗。全部是确定性代码, 模型绕不过去。

复核（submit_decision）：
  - 渠道代号必须是本次运行里出现过、而且现在还能走的;
  - 编码必须在样例库里（或明确 '待人工归类'）, 且合规检查跑过;
  - 用户排除的运输方式、带电硬过滤不能违反;
  - 超预算或运费超过货值时, 如果存在更便宜的单一渠道或试算过满足预算的分批方案, 就不能直接交一个超标的方案;
  - 分批方案两段都必须存在, 快线确实更快;
  - 理由、风险、下一步: 每条最多 80 字, 最多 5 条, 金额一律剔除（金额以卡片上系统算的为准）。
"""
import re

from src.agents import customs_agent
from . import tools

# 金额剔除（文档承诺"金额一律剔除"，所以这里必须真的兜住）：
#   1) 币种符号在前　　$5,000 / ¥300 / €1.2万
#   2) 数字 + 币种后缀　8500元 / 1.2万美元 / 33.17 美元
#   3) 中文数字 + 币种　一千二百美元 / 三千块 / 两万元
#   4) 数字 + 万亿k　　1.2万 / 15k
#   5) 裸大数　　　　　报价 8500 / 成本 3000
# 反面（不是钱，别误删）：件数、重量、体积、时效、型号、HS 码、日期。
_TOKEN = "（金额见卡片）"
_NOT_MONEY_TAIL = re.compile(
    r"^\s*(?:件|个|箱|台|套|只|条|张|票|批|天|小时|分钟|人|次|单|kg|KG|公斤|千克|吨|"
    r"米|寸|英寸|码|号|期|年|月|日|周|折|%|‰|mAh|Ah|MB|GB|m³|"
    r"PCS|pcs|CTN|ctn|CTNS|SET|set|SETS|PLT|plt|PALLET)")
_NOT_MONEY_HEAD = re.compile(r"(?:HS|hs|编码|型号|单号|货号|规格|税号)\s?$")

_MONEY_SYM = re.compile(
    r"(?:US\$|HK\$|RMB|CNY|USD|EUR|\$|¥|￥|€|£)\s?\d[\d,]*(?:\.\d+)?\s?(?:亿|万|k|K|w|W)?")
_MONEY_WORD = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s?(?:亿|万|k|K|w|W)?\s?"
    r"(?:美元|美金|元|块钱|块|人民币|欧元|港元|USD|RMB|CNY|EUR|usd|rmb|cny|eur)")
_MONEY_CN = re.compile(
    r"[零一二两三四五六七八九十百千万亿点]{1,9}\s?(?:万美元|美元|美金|万元|元|块钱|块|欧元|港元)")
_MONEY_CN_UNIT = re.compile(r"[一二两三四五六七八九][百千万亿](?![件个箱台套只条张票批天时人米吨])")
_MONEY_UNIT = re.compile(r"\d[\d,]*(?:\.\d+)?\s?(?:亿|万|[kKwW])(?![\dA-Za-z])")
_MONEY_BARE = re.compile(
    r"(?<![\d.,])(?<![A-Za-z])(?:\d{1,3}(?:,\d{3})+|\d{3,})(?:\.\d+)?(?![\d.,])")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def _is_money(s: str, start: int, end: int) -> bool:
    """裸数字要看前后文：1000件不是钱, 报价 8500 是钱, 2026-12-07 是日期。"""
    after = s[end:end + 8]
    before = s[max(0, start - 6):start]
    if _NOT_MONEY_TAIL.match(after):
        return False
    if _NOT_MONEY_HEAD.search(before):
        return False
    if re.match(r"^[-/.]\d", after) or re.search(r"\d[-/.]$", before):
        return False
    return True


def _strip_money(s: str) -> str:
    """先删确定是钱的（符号/币种后缀），再删需要看前后文的（裸数字）。"""
    s = _MONEY_SYM.sub(_TOKEN, s)
    s = _MONEY_WORD.sub(_TOKEN, s)
    s = _MONEY_CN.sub(_TOKEN, s)
    s = _MONEY_CN_UNIT.sub(_TOKEN, s)
    s = _MONEY_UNIT.sub(lambda m: _TOKEN if _is_money(s, m.start(), m.end()) else m.group(0), s)
    s = _MONEY_BARE.sub(lambda m: _TOKEN if _is_money(s, m.start(), m.end()) else m.group(0), s)
    return s


def clean_text(s, limit: int = 80) -> str:
    s = _CTRL.sub(" ", str(s or ""))
    s = _strip_money(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def clean_list(items, limit_items: int = 5) -> list:
    out = []
    for x in (items or [])[:limit_items]:
        t = clean_text(x)
        if t:
            out.append(t)
    return out


def _type_ok(spec: dict, v) -> bool:
    t = spec.get("type")
    if t == "string":
        return isinstance(v, str)
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return tools.is_finite_number(v)
    if t == "array":
        return isinstance(v, list)
    if t == "object":
        return isinstance(v, dict)
    if t == "boolean":
        return isinstance(v, bool)
    return True


def validate_args(name: str, args) -> tuple:
    """按工具 schema 校验参数。返回 (清洗后的参数, 错误说明或 "")。"""
    if name not in tools.NAMES:
        return None, f"没有这个工具: {str(name)[:40]}"
    if not isinstance(args, dict):
        return None, "参数必须是 JSON 对象"
    schema = next(s for s in tools.SCHEMAS if s["function"]["name"] == name)["function"]["parameters"]
    props = schema["properties"]
    clean = {}
    for k in schema.get("required", []):
        if k not in args or args[k] in (None, ""):
            return None, f"缺少参数 {k}"
    for k, v in args.items():
        if k not in props:
            continue  # 多余参数直接丢掉
        spec = props[k]
        if v is None:
            continue
        if spec.get("type") == "integer" and tools.is_finite_number(v) and float(v).is_integer():
            v = int(v)
        if not _type_ok(spec, v):
            return None, f"参数 {k} 类型不对"
        if "enum" in spec and v not in spec["enum"]:
            return None, f"参数 {k} 只能是 {'/'.join(spec['enum'])}"
        if spec.get("type") == "array" and "items" in spec and "enum" in spec["items"]:
            if any(x not in spec["items"]["enum"] for x in v):
                return None, f"参数 {k} 里有不认识的值"
        if spec.get("type") in ("number", "integer"):
            if "minimum" in spec and v < spec["minimum"]:
                return None, f"参数 {k} 不能小于 {spec['minimum']}"
            if "maximum" in spec and v > spec["maximum"]:
                return None, f"参数 {k} 不能大于 {spec['maximum']}"
        if spec.get("type") == "string":
            v = v.strip()[:120]
        clean[k] = v
    return clean, ""


def _min_single_cost(ctx) -> float:
    return min((s["cost_usd"] for s in ctx.scored.values()), default=None)


def verify_submission(ctx, args) -> tuple:
    """返回 (清洗后的方案, [问题])。没有问题才算通过。"""
    problems = []
    p = ctx.profile
    ref = str(args.get("channel_ref", "")).strip().upper()
    hs = str(args.get("hs_code", "")).strip()
    split = args.get("split") if isinstance(args.get("split"), dict) and args.get("split") else None

    if ref not in ctx.scored:
        problems.append(f"渠道代号 {ref or '空'} 不存在, 只能用 shortlist_channels 给出的代号")
    if hs != "待人工归类" and customs_agent.sample_by_code(hs) is None:
        problems.append("HS 编码不在样例库; 从 classify_hs 候选里选, 或填 '待人工归类'")
    elif hs != "待人工归类" and hs not in {c["hs_code"] for c in ctx.hs_candidates}:
        problems.append("HS 编码不在本次 classify_hs 的候选里")
    if ctx.compliance is None:
        problems.append("还没做 check_compliance")
    elif hs and hs != ctx.compliance.get("hs_code") and hs != "待人工归类":
        problems.append("提交的编码和合规检查用的编码不一致, 先对这个编码做 check_compliance")

    if not problems:
        ch = ctx.refs[ref]
        fam = {"空运专线": "空运", "商业快递": "商业快递", "海运专线": "海运", "铁路": "铁路"}.get(ch["mode"], ch["mode"])
        if fam in (p.get("exclude_modes") or []):
            problems.append(f"用户明确不要{fam}")
        if p.get("has_battery") and "带电" not in ch["supports"]:
            problems.append("带电货不能走这个渠道")
        if any(c["id"] == ch["id"] for c, _ in ctx.blocked):
            problems.append("这个渠道已被规则拦下")

    plan_cost = None
    if not problems and split:
        f = str(split.get("fast_ref", "")).strip().upper()
        s = str(split.get("slow_ref", "")).strip().upper()
        share = split.get("fast_share")
        if f not in ctx.scored or s not in ctx.scored or f == s:
            problems.append("分批方案的两个代号必须都存在且不同")
        elif not tools.is_finite_number(share) or not 0.1 <= share <= 0.9:
            problems.append("fast_share 要在 0.1 到 0.9 之间")
        elif ctx.scored[f]["days_max"] >= ctx.scored[s]["days_max"]:
            problems.append("分批的快线必须比慢线快")
        elif ref not in (f, s):
            problems.append("channel_ref 要是分批方案里的一段")
        else:
            split = {"fast_ref": f, "slow_ref": s, "fast_share": round(float(share), 2)}
            plan_cost = tools.split_cost(ctx, f, s, split["fast_share"])
    if not problems and plan_cost is None:
        plan_cost = ctx.scored[ref]["cost_usd"]

    if not problems:
        budget = p.get("freight_budget_usd")
        value = p.get("value_usd") or 0
        cheapest = _min_single_cost(ctx)
        ok_splits = [x for x in ctx.splits if budget and x["cost_usd"] <= budget]
        if budget and plan_cost > budget:
            if (cheapest is not None and cheapest <= budget) or ok_splits:
                problems.append("这个方案超出运费预算, 而已有满足预算的选择（更便宜的渠道或分批方案）")
            elif not ctx.splits and len(ctx.scored) >= 2 and _has_fast_slow_pair(ctx):
                problems.append("超出运费预算: 先用 evaluate_split 试一下分批方案")
        if value and plan_cost > value and cheapest is not None and cheapest < plan_cost and not split:
            problems.append("运费超过货值, 而存在更便宜的可行渠道; 换渠道或试分批")

    reasons = clean_list(args.get("reasons"))
    if not problems and not reasons:
        problems.append("至少写一条理由")
    sub = {"channel_ref": ref, "hs_code": hs, "split": split, "reasons": reasons,
           "risks": clean_list(args.get("risks")), "next_actions": clean_list(args.get("next_actions")),
           "plan_cost_usd": plan_cost}
    return sub, problems


def _has_fast_slow_pair(ctx) -> bool:
    days = sorted({s["days_max"] for s in ctx.scored.values()})
    return len(days) >= 2
