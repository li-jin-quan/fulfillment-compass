"""
成本引擎：把各项钱加一块, 看看总共花多少, 哪块最贵。纯计算, 不碰模型。

别人只给你一个运费数字, 我们告诉你运费可能只是小头, 关税和汇损才是吃掉利润的那个。

关税率由报关预检按目的地给出（样例库只收了美国普通税率, 其余目的地是粗估, 口径会写明）。
仓储、尾程费率是 demo 参数。
"""
STORAGE_RATE = 0.02         # 仓储成本占货值 2%
LAST_MILE = 3.5             # 尾程 per kg
FREIGHT_ALERT = 0.5         # 头程超过货值这个比例就报警


def freight_alert(value: float, freight: float, chosen: dict, feasible: list) -> list:
    """运费合理性检查。在全部可行渠道里找更便宜的, 不只看前三名。"""
    if not value or freight <= value * FREIGHT_ALERT:
        return []
    pct = round(freight / value * 100)
    cheaper = [c for c in (feasible or []) if c["cost_usd"] < freight]
    if cheaper:
        best = min(cheaper, key=lambda c: c["cost_usd"])
        return [f"头程运费 ${freight:,.0f} 是货值的 {pct}% — 改走 {best['id']}"
                f"（约 ${best['cost_usd']:,.0f}，{best['days']} 天）可省 ${freight - best['cost_usd']:,.0f}"]
    return [f"头程运费 ${freight:,.0f} 是货值的 {pct}%，而且没有更便宜的可行渠道 — "
            f"这票货按当前重量和货值不划算，考虑拼柜、调整货量或换目的仓"]


def build(profile: dict, channels: list, customs: dict, ops: dict, chosen: dict = None,
          feasible: list = None) -> dict:
    value = profile["value_usd"]
    weight = profile["weight_kg"]
    chosen = chosen or (channels[0] if channels else None)

    freight = chosen["cost_usd"] if chosen else 0
    rate = customs.get("duty_rate")
    duty_basis = customs.get("duty_basis") or ""
    if rate is None:
        rate = 0.08
        duty_basis = duty_basis or "HS 未命中, 按平均 8% 粗估"
    duty = round(value * rate, 2)
    storage = round(value * STORAGE_RATE, 2)
    last_mile = round(weight * LAST_MILE, 2)
    # 汇损: 用最优结汇窗口 vs 即期 的差（不按最优窗口结汇的机会成本）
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

    warnings = freight_alert(value, freight, chosen, feasible if feasible is not None else channels)
    budget = profile.get("freight_budget_usd")
    if budget and freight > budget:
        warnings.append(f"头程运费 ${freight:,.0f} 超出运费预算 ${budget:,.0f}")
    notes = [customs["duty_note"]] if customs.get("duty_note") else []

    return {
        "notes": notes,
        "items": items,
        "total_usd": total,
        "total_pct_of_value": round(total / value * 100, 2) if value else 0,
        "freight_pct_of_value": round(freight / value * 100, 1) if value else 0,
        "channel": chosen["id"] if chosen else "",
        "duty_basis": duty_basis,
        "biggest_cost": biggest,
        "warnings": warnings,
        "insight": f"最大成本项是「{biggest}」, 占总成本 {round(items[biggest]/total*100,1) if total else 0}% —— 优先优化这里",
        "basis": f"{duty_basis}; 仓储率{STORAGE_RATE}/尾程${LAST_MILE}/kg (demo 参数)",
    }
