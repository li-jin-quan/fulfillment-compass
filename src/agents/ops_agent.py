"""
仓储 + 结汇 agent：算备多少货, 顺带看看钱什么时候换划算。

先给个能跑的版本, 学生接着改：
  1. 备货现在就是乘个安全系数, 以后接销量预测
  2. 汇率是写死的快照, 以后换实时接口
  3. 多仓调拨还没做（美西爆仓美东断货那个问题）
"""
import json
import os

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "fx_snapshot.json")


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def advise(profile: dict) -> dict:
    fx = _load()
    qty = profile["quantity"]
    # 简单规则: 备货 = 本次量 * 1.3 安全系数, 分两批
    restock = int(qty * 1.3)
    windows = fx["settlement_windows"]
    best = max(windows, key=lambda w: float(w["rate"]))
    return {
        "restock": {
            "suggest_qty": restock,
            "split": f"首批 {int(restock*0.6)} 件走快线, 次批 {restock-int(restock*0.6)} 件走慢线",
            "basis": "安全系数1.3 + 快慢线分拆 (demo 规则)",
        },
        "fx": {
            "base_rate": fx["rate"],
            "best_window": best["label"],
            "best_rate": best["rate"],
            "note": fx["fx_loss_note"],
            "basis": f"{DATA} - 快照 as_of {fx['as_of']}",
        },
    }
