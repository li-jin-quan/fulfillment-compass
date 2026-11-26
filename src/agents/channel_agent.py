"""
渠道 Agent (学生 A 负责完善, 这里是能跑的 baseline)
输入: 货物画像 dict
输出: Top3 渠道候选, 三维打分

TODO(学生A):
  1. 把打分权重做成可配置(目前硬编码)
  2. 加入目的地/品类的渠道适配(带电货不能走普货专线)
  3. 接入真实报价 API(目前读 data/channels.json 样例)
"""
import json
import os

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "channels.json")

# 打分权重: 成本/时效/稳定性 (总和=1)
W_COST, W_TIME, W_RELIABILITY = 0.45, 0.30, 0.25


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
    channels = [c for c in _load_channels()
                if profile["category"] in c["supports"] or "普货" in c["supports"]]
    if not channels:
        channels = _load_channels()

    costs = [c["rate_per_kg"] * profile["weight_kg"] for c in channels]
    times = [(c["days_min"] + c["days_max"]) / 2 for c in channels]
    rels = [c["reliability"] for c in channels]

    c_norm, t_norm = _normalize(costs), _normalize(times)
    r_norm = _normalize([-r for r in rels])  # reliability 越大越好, 取负后越小越好

    scored = []
    for i, c in enumerate(channels):
        score = W_COST * c_norm[i] + W_TIME * t_norm[i] + W_RELIABILITY * r_norm[i]
        scored.append({
            "id": c["id"], "mode": c["mode"],
            "cost_usd": round(costs[i], 2),
            "days": f"{c['days_min']}-{c['days_max']}",
            "reliability": c["reliability"],
            "score": round(score, 3),
            "why": c["notes"],
            "basis": f"{DATA} - 成本权重{W_COST}/时效{W_TIME}/稳定性{W_RELIABILITY}",
        })
    scored.sort(key=lambda x: -x["score"])
    return scored[:3]
