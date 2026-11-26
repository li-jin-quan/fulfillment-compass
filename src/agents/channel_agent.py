"""
渠道 agent：挑三条最合适的路线出来。
吃的是货物画像, 吐的是排好序的候选渠道。

两个关键规矩：
  1. 带电的货只能走支持带电的渠道, 这是硬过滤, 不是扣分。
     蓝牙耳机走普货专线, 到了口岸直接卡住, 给它打再高的分也是害人。
  2. 加急的货, 时效权重自动往上调, 不用用户自己选。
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


def _load_channels():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)["channels"]


def _normalize(vals):
    """归一化到 0-1, 越小越好的指标先反向。"""
    lo, hi = min(vals), max(vals)
    if hi == lo:
        return [1.0] * len(vals)
    return [(hi - v) / (hi - lo) for v in vals]


def recommend(profile: dict) -> list:
    all_channels = _load_channels()
    urgent = profile.get("urgent", False)
    heavy = profile["weight_kg"] > HEAVY_KG
    if urgent:
        w_cost, w_time, w_rel = W_COST_URGENT, W_TIME_URGENT, W_RELIABILITY_URGENT
    elif heavy:
        w_cost, w_time, w_rel = W_COST_HEAVY, W_TIME_HEAVY, W_RELIABILITY_HEAVY
    else:
        w_cost, w_time, w_rel = W_COST, W_TIME, W_RELIABILITY

    # 第一步: 能走的渠道。带电是硬门槛。
    channels = all_channels
    if profile.get("has_battery"):
        channels = [c for c in all_channels if "带电" in c["supports"]]

    # 第二步: 品类对口。普货谁都能走, 带电的货只在带电渠道里挑。
    cat = profile["category"]
    preferred = [c for c in channels
                 if cat in c["supports"] or ("普货" in c["supports"] and not profile.get("has_battery"))]

    # 挑选池: 品类对口的优先, 一个都没有再退回全部能走的
    pool = preferred if preferred else channels
    filtered_note = ""
    if profile.get("has_battery") and len(pool) < len(all_channels):
        filtered_note = f"带电货硬过滤: {len(all_channels)}条渠道里只有{len(pool)}条能接"

    costs = [c["rate_per_kg"] * profile["weight_kg"] for c in pool]
    times = [(c["days_min"] + c["days_max"]) / 2 for c in pool]
    rels = [c["reliability"] for c in pool]

    c_norm, t_norm = _normalize(costs), _normalize(times)
    r_norm = _normalize([-r for r in rels])  # reliability 越大越好, 取负后越小越好

    scored = []
    for i, c in enumerate(pool):
        score = w_cost * c_norm[i] + w_time * t_norm[i] + w_rel * r_norm[i]
        scored.append({
            "id": c["id"], "mode": c["mode"],
            "cost_usd": round(costs[i], 2),
            "days": f"{c['days_min']}-{c['days_max']}",
            "reliability": c["reliability"],
            "score": round(score, 3),
            "why": c["notes"] + ("(加急模式: 时效优先)" if urgent else "(重货模式: 成本优先)" if heavy else ""),
            "basis": "data/channels.json - 成本%.2f/时效%.2f/稳定性%.2f%s" % (
                w_cost, w_time, w_rel, "; " + filtered_note if filtered_note else ""),
        })
    scored.sort(key=lambda x: -x["score"])
    return scored[:3]
