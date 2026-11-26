"""
成本引擎 (教练实现)
汇总各 agent 输出, 算到岸成本, 标出最大成本黑洞

这是整个作品的"决策卡核心"——把分散的四域数据变成一页能算清的账。
"""
DUTY_RATE = 0.08       # demo 平均关税率 8%
STORAGE_RATE = 0.02    # 仓储成本占货值 2%
LAST_MILE = 3.5        # 尾程 per kg


def build(profile: dict, channels: list, customs: dict, ops: dict) -> dict:
    value = profile["value_usd"]
    weight = profile["weight_kg"]

    freight = channels[0]["cost_usd"] if channels else 0
    duty = round(value * DUTY_RATE, 2)
    storage = round(value * STORAGE_RATE, 2)
    last_mile = round(weight * LAST_MILE, 2)
    # 汇损: 用最优结汇窗口 vs 即期 的差
    fx_rate = float(ops["fx"]["best_rate"])
    base_rate = float(ops["fx"]["base_rate"])
    fx_loss = round(value * abs(fx_rate - base_rate) / base_rate, 2) if base_rate else 0

    items = {
        "头程运费": freight,
        "关税": duty,
        "仓储": storage,
        "尾程派送": last_mile,
        "汇损(机会成本)": fx_loss,
    }
    total = round(sum(items.values()), 2)
    biggest = max(items, key=items.get)

    return {
        "items": items,
        "total_usd": total,
        "total_pct_of_value": round(total / value * 100, 2) if value else 0,
        "biggest_cost": biggest,
        "insight": f"最大成本项是「{biggest}」, 占总成本 {round(items[biggest]/total*100,1) if total else 0}% —— 优先优化这里",
        "basis": f"关税率{DUTY_RATE}/仓储率{STORAGE_RATE}/尾程${LAST_MILE}/kg (demo 参数, 待接入真实税则)",
    }
