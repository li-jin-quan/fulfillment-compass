"""
渠道 agent：在能走的渠道里打分排序。
吃的是货物画像, 吐的是排好序的候选渠道（价格是对外报价, 底价在私有库里, 这里看不到）。

几个规矩：
  1. 带电的货只能走支持带电的渠道, 这是硬过滤, 不是扣分。
     蓝牙耳机走普货专线, 到了口岸直接卡住, 给它打再高的分也是害人。
  2. 用户明说不要的运输方式（"不要空运"）也是硬过滤。
  3. 加急的货, 时效权重自动往上调; 重货（>500kg）成本权重往上调。
"""
import json
import os

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "channels.json")

# 默认权重: 成本/时效/稳定性 (总和=1)
W_COST, W_TIME, W_RELIABILITY = 0.45, 0.30, 0.25
# 加急时改成这套
W_COST_URGENT, W_TIME_URGENT, W_RELIABILITY_URGENT = 0.15, 0.60, 0.25
# 重货(超过500kg)成本是决策主导, 成本权重拉高
HEAVY_KG = 500
W_COST_HEAVY, W_TIME_HEAVY, W_RELIABILITY_HEAVY = 0.70, 0.10, 0.20

PRIORITY_WEIGHTS = {
    "cost": (0.70, 0.10, 0.20),
    "speed": (0.15, 0.60, 0.25),
    "balanced": (W_COST, W_TIME, W_RELIABILITY),
    "reliability": (0.25, 0.25, 0.50),
}

# 运输方式 -> 大类, 用于"不要空运"这种排除
MODE_FAMILY = {"空运专线": "空运", "商业快递": "商业快递", "海运专线": "海运", "铁路": "铁路"}


def _load_channels():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)["channels"]


def _normalize(vals):
    """归一化到 0-1, 越小越好的指标先反向。"""
    lo, hi = min(vals), max(vals)
    if hi == lo:
        return [1.0] * len(vals)
    return [(hi - v) / (hi - lo) for v in vals]


def weights_for(profile: dict, priority: str = None) -> tuple:
    if priority in PRIORITY_WEIGHTS:
        return PRIORITY_WEIGHTS[priority], priority
    if profile.get("urgent"):
        return (W_COST_URGENT, W_TIME_URGENT, W_RELIABILITY_URGENT), "speed"
    if profile.get("weight_kg", 0) > HEAVY_KG:
        return (W_COST_HEAVY, W_TIME_HEAVY, W_RELIABILITY_HEAVY), "cost"
    return (W_COST, W_TIME, W_RELIABILITY), "balanced"


def eligible(profile: dict, exclude_modes=None, max_days=None, channels=None) -> tuple:
    """能走的渠道 + 被过滤掉的原因。返回 (渠道列表, [说明])。"""
    all_channels = channels if channels is not None else _load_channels()
    excl = set(exclude_modes if exclude_modes is not None else profile.get("exclude_modes") or [])
    notes = []
    pool = list(all_channels)
    dest = profile.get("destination")
    if dest:
        before = len(pool)
        pool = [c for c in pool if not c.get("lanes") or dest in c["lanes"]]
        if len(pool) < before:
            notes.append(f"线路不覆盖{dest}: 去掉 {before - len(pool)} 条")
    if profile.get("has_battery"):
        before = len(pool)
        pool = [c for c in pool if "带电" in c["supports"]]
        if len(pool) < before:
            notes.append(f"带电货硬过滤: {before} 条渠道里只有 {len(pool)} 条能接")
    if excl:
        before = len(pool)
        pool = [c for c in pool if MODE_FAMILY.get(c["mode"], c["mode"]) not in excl]
        if len(pool) < before:
            notes.append("按要求排除: " + "、".join(sorted(excl)))
    if max_days:
        before = len(pool)
        pool = [c for c in pool if c["days_max"] <= max_days]
        if len(pool) < before:
            notes.append(f"时效上限 {max_days} 天, 去掉 {before - len(pool)} 条")
    # 品类对口优先: 普货谁都能走, 带电的货只在带电渠道里挑
    cat = profile.get("category")
    preferred = [c for c in pool
                 if cat in c["supports"] or ("普货" in c["supports"] and not profile.get("has_battery"))]
    return (preferred or pool), notes


def score(profile: dict, pool: list, priority: str = None, notes=None) -> list:
    """给渠道打分, 返回全部（按分数降序）。"""
    if not pool:
        return []
    (w_cost, w_time, w_rel), mode = weights_for(profile, priority)
    weight = profile["weight_kg"]
    costs = [c["rate_per_kg"] * weight for c in pool]
    times = [(c["days_min"] + c["days_max"]) / 2 for c in pool]
    rels = [c["reliability"] for c in pool]
    # 按"与最优值的比例"打分（最便宜/最快/最稳 = 1）。旧的最小-最大归一化在只有两三个候选时会把
    # 差一点放大成 0 分对满分, 比如贵 3 倍、快 15 天的快递和海快被打成 0.55 对 0.45。
    c_norm = [min(costs) / c if c else 1.0 for c in costs]
    t_norm = [min(times) / t if t else 1.0 for t in times]
    r_norm = [r / max(rels) if max(rels) else 1.0 for r in rels]
    tag = {"speed": "(时效优先)", "cost": "(成本优先)", "reliability": "(稳定优先)"}.get(mode, "")
    extra = "; " + "; ".join(notes) if notes else ""
    scored = []
    for i, c in enumerate(pool):
        s = w_cost * c_norm[i] + w_time * t_norm[i] + w_rel * r_norm[i]
        scored.append({
            "id": c["id"], "mode": c["mode"],
            "cost_usd": round(costs[i], 2),
            "days": f"{c['days_min']}-{c['days_max']}",
            "days_max": c["days_max"],
            "reliability": c["reliability"],
            "score": round(s, 3),
            "why": c["notes"] + tag,
            "basis": "data/channels.json 对外报价 - 成本%.2f/时效%.2f/稳定性%.2f%s" % (w_cost, w_time, w_rel, extra),
        })
    scored.sort(key=lambda x: -x["score"])
    return scored


def feasible(profile: dict, priority: str = None, exclude_modes=None, max_days=None) -> list:
    pool, notes = eligible(profile, exclude_modes, max_days)
    return score(profile, pool, priority, notes)


def recommend(profile: dict) -> list:
    return feasible(profile)[:3]
