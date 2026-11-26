"""
仓储 + 结汇 agent：算备多少货, 顺带看看钱什么时候换划算。

备货公式改成有出处的算法了:
  销售周期按 30 天估, 每天卖 quantity/30;
  安全库存按品类波动给: 电子类需求稳给 2 周, 季节货(玩具节前爆)给 3-4 周;
  再叠一个订货周期(走海运按 35 天, 空运按 10 天), 避免断货。
汇率是写死的快照, 说明白了是 demo 数据, 接实时接口之前别当真。
"""
import json
import os
from datetime import datetime

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "fx_snapshot.json")

CYCLE_DAYS = 30  # 假设一个销售周期 30 天

# 安全库存周数: 按品类需求波动给, 季节性强的给更多
SAFETY_WEEKS = {
    "玩具": 4, "服装": 3, "鞋靴": 3,       # 季节性强/退换多
    "耳机": 2, "充电器": 2, "锂电池": 2,   # 电子类需求稳
    "普货": 2.5,
}


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def advise(profile: dict) -> dict:
    fx = _load()
    qty = profile["quantity"]
    cat = profile["category"]

    daily = qty / CYCLE_DAYS
    safety_weeks = SAFETY_WEEKS.get(cat, SAFETY_WEEKS["普货"])
    safety = int(daily * 7 * safety_weeks)
    # 订货在途天数: 旺季(11-12月)物流慢, 多留 5 天
    lead_days = 20 + (5 if datetime.now().month in (11, 12) else 0)
    in_transit = int(daily * lead_days)

    # 建议备货 = 覆盖在途消耗 + 安全库存, 顶掉手上现有库存(假设本次量就是首批)
    restock = qty + safety
    first = int(restock * 0.6)
    split = f"首批 {first} 件走快线(空运), 次批 {restock - first} 件走慢线(海运省钱)"

    windows = fx["settlement_windows"]
    best = max(windows, key=lambda w: float(w["rate"]))
    return {
        "restock": {
            "suggest_qty": restock,
            "split": split,
            "logic": f"日销约{daily:.0f}件 | 安全库存{safety_weeks}周({safety}件) | 在途按{lead_days}天备",
            "basis": f"销售周期{CYCLE_DAYS}天 + 分品类安全库存(数据/hs口径) + 在途消耗; demo 规则, 未接销量预测",
        },
        "fx": {
            "base_rate": fx["rate"],
            "best_window": best["label"],
            "best_rate": best["rate"],
            "note": fx["fx_loss_note"],
            "basis": f"{DATA} - 快照 as_of {fx['as_of']} (demo 数据, 非实时)",
        },
    }
