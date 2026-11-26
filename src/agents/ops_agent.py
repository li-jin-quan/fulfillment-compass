"""
仓储 + 支付 Agent (学生 B 负责完善, 这里是能跑的 baseline)
输入: 货物画像 dict
输出: 备货建议 + 结汇窗口

TODO(学生B):
  1. 备货量接入销量预测(目前简单规则)
  2. 结汇窗口接入实时汇率 API
  3. 加入多仓调拨(美西/美东库存平衡)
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
