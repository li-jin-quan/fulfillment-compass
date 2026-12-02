"""
出卡：把运行上下文里的真值组装成决策卡, 再按角色投影。

  build(ctx)            -> 完整卡（含内部字段, 只在服务端）
  for_role(card, role)  -> 给页面的卡: customer 去掉 internal 段, 报价向上取整到 $50

金额、税率、天数、HS 编码全部来自本地结构化计算; 模型只贡献理由/风险/下一步的文字（已剔除金额）。
"""
import copy
import math

from src import cost_engine
from src.agents import ops_agent

HONEST = ("以上仅为辅助决策参考，不替代报关行，不出具法律效力报关单，不承诺最终税率与查验结果；"
          "演示中的渠道报价、协议底价与规则均为模拟数据。")


def _round_up(x: float, step: int = 50) -> int:
    return int(math.ceil((x or 0) / step) * step)


def _round_money(text: str) -> str:
    """客户视图里的金额一律取整到 $50, 防止用多次查询的差值反推每公斤价格。"""
    import re
    return re.sub(r"\$([\d,]+(?:\.\d+)?)",
                  lambda m: "约 $" + f"{_round_up(float(m.group(1).replace(',', ''))):,}", text)


def _plan(ctx):
    """把提交的方案变成 (主渠道条目, 分批信息, 成本用的条目)。"""
    sub = ctx.submission or {}
    ref = sub.get("channel_ref")
    main = ctx.scored.get(ref) if ref else None
    split = sub.get("split")
    if split and split.get("fast_ref") in ctx.scored and split.get("slow_ref") in ctx.scored:
        f, s = ctx.scored[split["fast_ref"]], ctx.scored[split["slow_ref"]]
        share = split["fast_share"]
        blended = round(f["cost_usd"] * share + s["cost_usd"] * (1 - share), 2)
        entry = {"id": f"{f['id']} + {s['id']}", "mode": s["mode"], "cost_usd": blended,
                 "days": f"{f['days']} / {s['days']}", "days_max": s["days_max"], "reliability": s["reliability"]}
        info = {"fast": f["id"], "slow": s["id"], "fast_share": share,
                "fast_days": f["days"], "slow_days": s["days"]}
        return main or f, info, entry
    return main, None, main


def build(ctx, failed: str = "") -> dict:
    p = ctx.profile
    main, split, entry = _plan(ctx)
    customs = ctx.compliance
    fx = ops_agent.fx_window()
    card = {
        "run_id": ctx.run_id, "engine": ctx.engine, "model": ctx.model, "kb_version": ctx.kb.version,
        "shipment": {k: p.get(k) for k in ("category", "product_name", "destination", "has_battery", "urgent",
                                            "quantity", "weight_kg", "value_usd", "freight_budget_usd",
                                            "exclude_modes", "inferred_fields")},
        "source": ctx.source, "file_name": ctx.file_name,
        "honest": HONEST,
    }
    if failed or not entry:
        card["failed"] = failed or "没有形成方案"
        card["privacy"] = _privacy(ctx)
        card["internal"] = {"rule_notes": _rule_notes(ctx)}
        return card

    feasible = list(ctx.scored.values())
    cost = cost_engine.build(p, [entry], customs or {"duty_rate": None}, {"fx": fx}, chosen=entry, feasible=feasible)
    restock = ops_agent.restock(p, {"mode": entry["mode"], "id": entry["id"], "days_max": entry.get("days_max")},
                                feasible)
    if split:
        restock["split"] = (f"首批 {int(split['fast_share'] * 100)}% 走 {split['fast']}（{split['fast_days']} 天, 先上架）, "
                            f"其余走 {split['slow']}（{split['slow_days']} 天, 省运费）")
    sub = ctx.submission or {}
    alts = []
    for r, s in sorted(ctx.scored.items(), key=lambda kv: kv[1]["cost_usd"]):
        if s["id"] in (entry["id"], (main or {}).get("id")):
            continue
        alts.append({"name": s["id"], "mode": s["mode"], "days": s["days"], "price_usd": s["cost_usd"],
                     "flags": [{"code": h.id, "message": h.public_message} for h in ctx.hits_by.get(s["id"], [])]})
    chan_flags = []
    for cid in ([split["fast"], split["slow"]] if split else [entry["id"]]):
        chan_flags += [{"code": h.id, "message": h.public_message} for h in ctx.hits_by.get(cid, [])]
        chan_flags += ctx.community_flags.get(cid, [])
    card["decision"] = {
        "channel": {"name": entry["id"], "mode": entry["mode"], "days": entry["days"],
                    "reliability": entry["reliability"], "price_usd": entry["cost_usd"], "flags": chan_flags},
        "split": split,
        "alternatives": alts[:3],
        "reasons": sub.get("reasons", []), "risks": sub.get("risks", []),
        "next_actions": sub.get("next_actions", []),
        "review_notes": sub.get("review_notes", []),
    }
    card["customs"] = customs
    card["compliance_rules"] = [{"code": h.id, "message": h.public_message} for h in ctx.shipment_hits]
    card["cost"] = cost
    card["restock"] = restock
    card["fx"] = fx
    card["intel"] = _intel(ctx)
    card["privacy"] = _privacy(ctx)
    card["internal"] = _internal(ctx, entry, split)
    return card


def _https(u) -> str:
    # 只放行 https 链接（接口返回 javascript: 之类的地址时不渲染成链接）
    return u if str(u or "").lower().startswith("https://") else ""


def _src_view(x: dict) -> dict:
    return {"title": x["title"], "url": _https(x["url"]), "author": x["author"], "authority": x["authority"],
            "edited_at": x["edited_at"], "quote": x["quote"], "commercial": x.get("commercial", False),
            "badge": (x.get("badge") or "")[:40], "source": x.get("source", "search")}


def _intel(ctx) -> dict:
    """知乎社区经验: 生效的社区共识（带证据和它改了什么）、待印证的、过滤统计、改变前后对照。"""
    out = {"status": "skipped", "items": [], "adopted": [], "pending": [], "deltas": [], "filtered": {},
           "posts": len(ctx.community_posts), "queries": [], "compare": None}
    for it in ctx.intel:
        r = it["result"]
        out["queries"].append(it["query"] if it.get("mode") != "answers" else "读问题下的回答")
        if not r.ok:
            if out["status"] in ("skipped",):
                out["status"] = r.error or "unavailable"
            continue
        if r.source == "snapshot":
            out["status"] = "snapshot"
            out["fetched_at"] = r.fetched_at
        elif out["status"] != "snapshot":
            out["status"] = "ok"
    a = ctx.community
    if a:
        out["filtered"] = a["filtered"]
        for x in a["adopted"]:
            out["adopted"].append({"id": x["id"], "label": x["label"], "effect": x["effect_text"], "n": x["n"],
                                   "personal": x["personal"], "high_authority": x["high_authority"],
                                   "sources": [_src_view(y) for y in x["sources"]]})
        for x in a["pending"]:
            out["pending"].append({"id": x["id"], "label": x["label"], "n": x["n"], "why": x.get("why_pending", ""),
                                   "sources": [_src_view(y) for y in x["sources"][:1]]})
        seen = set()
        for x in out["adopted"] + out["pending"]:
            for y in x["sources"]:
                if y["url"] and y["url"] not in seen:
                    seen.add(y["url"])
                    out["items"].append({**y, "topic": x["label"]})
    used = _plan_channels(ctx)
    out["deltas"] = [d for d in ctx.community_deltas if not d.get("channel") or d["channel"] in used]
    out["compare"] = _compare(ctx)
    return out


def _plan_channels(ctx) -> set:
    sub = ctx.submission or {}
    sp = sub.get("split")
    refs = [sp["fast_ref"], sp["slow_ref"]] if sp else [sub.get("channel_ref")]
    return {ctx.scored[r]["id"] for r in refs if r in ctx.scored}


def _compare(ctx):
    """社区共识把加急货的首批快线比例调高了: 给出不看知乎时的方案和运费, 让人看清知乎改了什么。"""
    from . import planner_local, tools
    sub = ctx.submission or {}
    sp = sub.get("split")
    if not sp or not planner_local.community_sea_days(ctx) or not ctx.profile.get("urgent"):
        return None
    base = planner_local.base_share(ctx.profile)
    if sp["fast_share"] <= base or sp["fast_ref"] not in ctx.scored or sp["slow_ref"] not in ctx.scored:
        return None
    with_cost = tools.split_cost(ctx, sp["fast_ref"], sp["slow_ref"], sp["fast_share"])
    budget = ctx.profile.get("freight_budget_usd")
    return {"without": {"fast_share": base, "freight_usd": tools.split_cost(ctx, sp["fast_ref"], sp["slow_ref"], base)},
            "with": {"fast_share": sp["fast_share"], "freight_usd": with_cost},
            "budget_ok": bool(budget) and with_cost <= budget,
            "fast": ctx.scored[sp["fast_ref"]]["id"], "slow": ctx.scored[sp["slow_ref"]]["id"],
            "by": next((x["label"] for x in (ctx.community or {}).get("adopted", [])
                        if (x["effect"].get("add_days") or {}).get("海运专线")), "")}


def _privacy(ctx) -> dict:
    recs = []
    for r in ctx.gate.records:
        recs.append({"dest": r.dest, "kind": r.kind, "bytes": r.bytes, "findings": dict(r.findings),
                     "blocked": r.blocked, "reason": r.reason})
    kept = ["精确货值、重量、数量（模型只看到档位）", "渠道报价金额、底价、返点、承运商名称", "私有规则的内部备注",
            "发给知乎的只有查询词（固定品类词 + 目的地 + 主题）, 不含任何客户信息"]
    if ctx.source == "file":
        kept.append("文件名、品名和文件全文（模型只拿到品类和数量 / 重量 / 货值的区间）")
    red = dict(ctx.safe.counts) if ctx.safe else {}
    if red:
        kept.append("原文里的 " + "、".join(f"{_KIND_CN.get(k, k)} {v} 处" for k, v in red.items()))
    return {"summary": ctx.gate.summary(), "records": recs, "redactions": red, "injection": ctx.injection,
            "kept_local": kept, "kb_version": ctx.kb.version}


_KIND_CN = {"COMPANY": "公司名", "PERSON": "联系人", "PHONE": "电话", "EMAIL": "邮箱", "BANK": "银行账号",
            "USCC": "信用代码", "IDCARD": "身份证", "TAXID": "税号", "DOCNO": "单据号", "ADDRESS": "地址",
            "AMOUNT": "金额"}


def _rule_notes(ctx) -> list:
    notes = []
    blocked_ids = {ch["id"] for ch, _ in ctx.blocked}
    for cid, hs in ctx.hits_by.items():
        if cid in blocked_ids:
            continue  # 被拦下的渠道只在下面记"谁拦的"
        for h in hs:
            notes.append({"code": h.id, "title": h.title, "note": h.internal_note})
    for h in ctx.shipment_hits:
        notes.append({"code": h.id, "title": h.title, "note": h.internal_note})
    for ch, hs in ctx.blocked:
        for h in hs:
            if h.effect.get("block"):
                notes.append({"code": h.id, "title": h.title, "note": h.internal_note, "blocked": ch["id"]})
    seen, out = set(), []
    for n in notes:
        k = (n["code"], n.get("blocked"))
        if k not in seen:
            seen.add(k)
            out.append(n)
    return out


def _internal(ctx, entry, split) -> dict:
    w = ctx.profile["weight_kg"]
    rows = []
    for r, s in sorted(ctx.scored.items(), key=lambda kv: kv[1]["cost_usd"]):
        e = ctx.kb.economics(ctx.refs[r], w, ctx.tier)
        rows.append({"ref": r, "name": s["id"], **e})
    plan = None
    if split:
        f = next(x for x in rows if x["name"] == split["fast"])
        s = next(x for x in rows if x["name"] == split["slow"])
        sh = split["fast_share"]
        plan = {k: round(f[k] * sh + s[k] * (1 - sh), 2)
                for k in ("price_usd", "base_cost_usd", "carrier_rebate_usd", "client_rebate_usd", "gross_margin_usd")}
    else:
        plan = next((x for x in rows if x["name"] == entry["id"]), None)
    if plan and plan.get("price_usd"):
        plan = dict(plan)
        plan["margin_pct"] = round(plan["gross_margin_usd"] / plan["price_usd"] * 100, 1)
    return {"tier": ctx.tier, "plan": plan, "channels": rows, "rule_notes": _rule_notes(ctx),
            "kb_version": ctx.kb.version}


def for_role(card: dict, role: str) -> dict:
    c = copy.deepcopy(card)
    if role == "internal":
        return c
    c.pop("internal", None)
    d = c.get("decision")
    if d:
        d["channel"]["price_usd"] = _round_up(d["channel"]["price_usd"])
        d["channel"]["price_rounded"] = True
        for a in d.get("alternatives", []):
            a["price_usd"] = _round_up(a["price_usd"])
            a["price_rounded"] = True
    if c.get("cost"):
        items = c["cost"]["items"]
        if "头程运费" in items:
            items["头程运费"] = _round_up(items["头程运费"])
        c["cost"]["total_usd"] = _round_up(sum(items.values()))
        c["cost"]["price_rounded"] = True
        c["cost"]["warnings"] = [_round_money(w) for w in c["cost"].get("warnings", [])]
    cmp_ = (c.get("intel") or {}).get("compare")
    if cmp_:
        for k in ("without", "with"):
            cmp_[k]["freight_usd"] = _round_up(cmp_[k]["freight_usd"])
        cmp_["price_rounded"] = True
    c["view_role"] = "customer"
    return c
