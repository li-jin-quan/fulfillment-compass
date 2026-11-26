"""
成本引擎：把各个 agent 算出来的钱加一块, 看看总共花多少, 哪块最贵。

这张表就是整个作品最值钱的地方。别人只给你一个运费数字,
我们告诉你运费可能只是小头, 关税和汇损才是吃掉利润的那个。

关税率优先用报关 agent 给的 HS 税率(美国普通税率),
样例库没命中才退回平均 8% 估。其余几个费率还是 demo 参数。
"""
DUTY_RATE_FALLBACK = 0.08   # 没命中 HS 时的平均关税率(粗估)
STORAGE_RATE = 0.02         # 仓储成本占货值 2%
LAST_MILE = 3.5             # 尾程 per kg


def build(profile: dict, channels: list, customs: dict, ops: dict) -> dict:
    value = profile["value_usd"]
    weight = profile["weight_kg"]

    freight = channels[0]["cost_usd"] if channels else 0
    rate = customs.get("duty_rate")
    if rate is None:
        rate = DUTY_RATE_FALLBACK
        duty_basis = "HS未命中, 按平均8%粗估"
    else:
        duty_basis = "HS %s 美国普通税率 %.1f%%" % (customs["hs_code"], rate * 100)
    duty = round(value * rate, 2)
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

    # 合理性检查: 运费比货值还贵, 这票走空运就是亏本买卖, 得直说
    warnings = []
    if freight > value * 0.5 and channels:
        cheap = min(channels, key=lambda c: c["cost_usd"])
        if cheap["cost_usd"] < freight:
            warnings.append(
                f"头程运费 ${freight:,.0f} 已超货值一半 — 这票更该走 {cheap['id']} "
                f"(约 ${cheap['cost_usd']:,.0f}), 空运只在货值高、重量轻时才划算"
            )

    return {
        "items": items,
        "total_usd": total,
        "total_pct_of_value": round(total / value * 100, 2) if value else 0,
        "duty_basis": duty_basis,
        "biggest_cost": biggest,
        "warnings": warnings,
        "insight": f"最大成本项是「{biggest}」, 占总成本 {round(items[biggest]/total*100,1) if total else 0}% —— 优先优化这里",
        "basis": f"{duty_basis}; 仓储率{STORAGE_RATE}/尾程${LAST_MILE}/kg (demo 参数)",
    }
