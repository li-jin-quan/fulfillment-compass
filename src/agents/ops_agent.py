"""
仓储 + 结汇 agent：算备多少货、什么时候补、分几批怎么走, 顺带看看钱什么时候换划算。

备货算法（本地确定性计算, 不碰模型）：
  日销 = 本批数量 / 30（假设本批覆盖一个 30 天销售周期, 未接销量预测）
  在途天数按所选渠道的运输方式: 海运 35 天 / 铁路 20 天 / 空运专线 10 天 / 商业快递 5 天,
           11–12 月旺季物流慢, 再加 5 天
  安全库存 = 日销 × 7 × 分品类安全周数（季节货多备, 电子类少备）
  建议备货 = 日销 × (30 + 在途天数) + 安全库存     —— 覆盖一个销售周期加补货在途期间的消耗
  补货点   = 日销 × 在途天数 + 安全库存             —— 库存降到这里就该下下一批
分批方式跟着所选渠道走: 选了海运/铁路就整批走慢线; 选了快线且有慢线可走才拆"首批快线 + 次批慢线";
带电货慢线走不了就整批走快线。不会再出现"渠道推荐海运、补货写空运"的自相矛盾。

汇率是写死的快照, 说明白了是 demo 数据, 接实时接口之前别当真。
"""
import json
import math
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

LEAD_DAYS = {"海运专线": 35, "铁路": 20, "空运专线": 10, "商业快递": 5}
SLOW_MODES = {"海运专线", "铁路"}
PEAK_MONTHS = (11, 12)
PEAK_EXTRA = 5
FAST_SHARE = 0.3  # 快线 + 慢线拆分时, 首批走快线的比例（够撑到慢线到仓）


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def lead_days(mode: str, month: int = None) -> int:
    month = month or datetime.now().month
    return LEAD_DAYS.get(mode, 20) + (PEAK_EXTRA if month in PEAK_MONTHS else 0)


def restock(profile: dict, chosen: dict = None, feasible: list = None, month: int = None) -> dict:
    qty = profile["quantity"]
    cat = profile["category"]
    mode = (chosen or {}).get("mode", "空运专线")
    lead = lead_days(mode, month)
    if (chosen or {}).get("days_max"):
        # 有具体渠道就按它自己的最长时效算在途（海快 22 天不该按普通海运 35 天算）
        lead = int(chosen["days_max"]) + (PEAK_EXTRA if (month or datetime.now().month) in PEAK_MONTHS else 0)

    daily = qty / CYCLE_DAYS
    safety_weeks = SAFETY_WEEKS.get(cat, SAFETY_WEEKS["普货"])
    safety = math.ceil(daily * 7 * safety_weeks)
    in_transit = math.ceil(daily * lead)
    suggest = math.ceil(daily * CYCLE_DAYS) + in_transit + safety
    reorder_point = in_transit + safety

    name = (chosen or {}).get("id", "所选渠道")
    slow_options = [c for c in (feasible or []) if c.get("mode") in SLOW_MODES]
    if mode in SLOW_MODES:
        split = f"整批 {suggest} 件走 {name}（慢线省钱）; 在途约 {lead} 天, 到仓前用现有库存顶上"
    elif slow_options and not profile.get("urgent"):
        slow = min(slow_options, key=lambda c: c["cost_usd"])
        first = math.ceil(suggest * FAST_SHARE)
        split = (f"首批 {first} 件走 {name}（先上架防断货）, 其余 {suggest - first} 件走 "
                 f"{slow['id']}（{slow['days']} 天, 省运费）")
    elif slow_options:
        slow = min(slow_options, key=lambda c: c["cost_usd"])
        split = (f"整批 {suggest} 件走 {name}（加急）; 下一批不急的话改走 {slow['id']} 能省运费")
    else:
        split = f"整批 {suggest} 件走 {name}（这票货没有可走的慢线）"

    return {
        "suggest_qty": suggest,
        "reorder_point": reorder_point,
        "lead_days": lead,
        "split": split,
        "logic": (f"本批 {qty} 件按 30 天卖完估算, 日销约 {daily:.0f} 件 | 补货在途 {lead} 天要消耗 {in_transit} 件 | "
                  f"安全库存 {safety_weeks} 周（{safety} 件）| 海外仓库存（含在途）降到 {reorder_point} 件时下下一批"),
        "basis": (f"销售周期 {CYCLE_DAYS} 天 + 在途 {lead} 天（{name}）+ 分品类安全库存; "
                  f"demo 规则, 未接销量预测"),
    }


def fx_window() -> dict:
    fx = _load()
    windows = fx["settlement_windows"]
    best = max(windows, key=lambda w: float(w["rate"]))
    return {
        "base_rate": fx["rate"],
        "best_window": best["label"],
        "best_rate": best["rate"],
        "windows": windows,
        "note": fx["fx_loss_note"],
        "basis": f"data/fx_snapshot.json - 快照 as_of {fx['as_of']} (demo 数据, 非实时)",
    }


def advise(profile: dict, chosen: dict = None, feasible: list = None) -> dict:
    return {"restock": restock(profile, chosen, feasible), "fx": fx_window()}
