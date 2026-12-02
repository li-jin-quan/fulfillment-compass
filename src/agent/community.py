"""
知乎社区闭环里决策之外的三件事：

  zhida_for_run(ctx)   出卡后页面再来取: 知乎直答对"这类货发这个目的地最近要注意什么"的综合答案。
                       直答不带逐条出处, 所以只给人看, 不改决策。问题只用固定品类词 + 目的地拼, 过出站口。
  share_draft(ctx)     经验回流知乎: 用户点了才生成。草稿只取客户视角的卡片 + 档位 + 百分比, 过出站口,
                       再逐项检查（客户信息、机密、精确数值）; 配上适合回答的知乎问题。系统不替用户发帖。
  radar()              出海热点雷达: 知乎热榜里和外贸、关税、海运、汇率相关的条目; 太少时补"近 7 天知乎出海热议"
                       （知乎搜索, 明确标注来源不同）。

额度：热榜、直答、问题发现每天各只有 100 次。热榜全站共用 30 分钟缓存; 直答按问题缓存 24 小时并设每日上限;
问题推荐由客户端缓存 24 小时并设上限。成功结果都写快照, 断网时用快照。
"""
import re
import threading
import time

from src.agents import parser_agent
from src.privacy import egress, pii, safe_fields
from . import render, tools

ZHIDA_TTL = 86400
ZHIDA_DAILY_CAP = 60
RADAR_TTL = 1800
RADAR_RETRY = 300
_lock = threading.Lock()
_zhida = {"cache": {}, "day": None, "calls": 0, "client": None}
_radar = {"at": 0.0, "data": None}

# 雷达只看标题: 摘要里顺带提到"美元""人民币"的社会新闻不算。"贸易"要带上下文（贸易战 / 摩擦 / 壁垒…）。
TRADE = re.compile(r"关税|海关|清关|出口|进口|外贸|跨境|出海|海运|空运|运价|集装箱|港口|码头|罢工|红海|苏伊士|巴拿马运河|"
                   r"汇率|人民币(?:贬值|升值|汇率)|制裁|出口管制|反倾销|反补贴|亚马逊|Temu|TEMU|SHEIN|TikTok|"
                   r"贸易(?:战|摩擦|壁垒|协定|顺差|逆差|政策|保护)|供应链|物流|中欧班列|货代")
# 适合回答的知乎问题: 要和物流、清关、跨境卖货直接相关
LOGI = re.compile(r"跨境|物流|清关|海运|空运|关税|货代|报关|海关|亚马逊|FBA|外贸|出海|头程|海外仓|认证")
MODE_NAME = {"空运专线": "空运专线", "商业快递": "国际快递", "海运专线": "海运专线", "铁路": "铁路专线"}


def _day(now: float) -> int:
    return int((now + 8 * 3600) // 86400)


def zhida_client():
    from src.intel import zhihu
    if _zhida["client"] is None:
        base = tools.zhihu_client()
        # 直答一次要十几秒: 单独的客户端, 长超时; 缓存在这一层做（24 小时 + 每日上限）
        _zhida["client"] = zhihu.ZhihuClient(timeout=30.0, cache_ttl=0, snapshot_path=getattr(base, "_snapshot_path", None))
    return _zhida["client"]


def zhida_question(profile: dict) -> str:
    word = tools.SEARCH_WORD.get(profile.get("category"), "跨境货物")
    dest = profile.get("destination") if profile.get("destination") in tools.DEST_ENUM else "海外"
    battery = "（带电）" if profile.get("has_battery") else ""
    return f"{word}{battery}从中国出口到{dest}，近半年在清关、查验、认证和物流时效上有哪些变化和常见的坑？请分点简要回答。"


def zhida_for_run(ctx, client=None, now=None) -> dict:
    now = time.time() if now is None else now
    q = zhida_question(ctx.profile)
    with _lock:
        hit = _zhida["cache"].get(q)
        if hit and now - hit["at"] < ZHIDA_TTL:
            return {**hit["data"], "cached": True}
    client = client or zhida_client()
    if client.enabled():
        with _lock:
            if _zhida["day"] != _day(now):
                _zhida["day"], _zhida["calls"] = _day(now), 0
            capped = _zhida["calls"] >= ZHIDA_DAILY_CAP
            if not capped:
                _zhida["calls"] += 1
        if capped:
            return {"status": "rate_limited", "question": q, "reason": "今天的直答额度用完了"}
        try:
            ctx.gate.check({"question": q}, "zhihu", "zhihu_zhida")
        except egress.EgressBlocked:
            return {"status": "blocked", "question": q, "reason": "问题被出站口拦截"}
    res = client.answer(q)
    if not res.ok:
        reason = {"disabled": "未配置知乎开放平台密钥", "timeout": "知乎直答超时", "rate_limited": "知乎直答限流",
                  "auth": "知乎密钥无效"}.get(res.error, "知乎直答暂不可用")
        return {"status": res.error or "unavailable", "question": q, "reason": reason}
    data = {"status": "snapshot" if res.source == "snapshot" else "ok", "question": q, "answer": res.answer,
            "fetched_at": res.fetched_at}
    with _lock:
        _zhida["cache"][q] = {"at": now, "data": data}
    return data


# ---------------------------------------------------------------- 经验帖
def _pct(x: float) -> int:
    """百分比取整到 5%: 足够说明成本结构, 又反推不出报价。"""
    return int(round(x / 5.0) * 5)


def _mode_by_name(ctx, name: str) -> str:
    """只取运输方式这一类公开说法（国际快递 / 海运专线…）, 不写渠道名。"""
    for ch in ctx.refs.values():
        if ch.get("id") == name:
            return MODE_NAME.get(ch.get("mode"), ch.get("mode") or "")
    return ""


def _cut(s: str, n: int = 60) -> str:
    s = (s or "").strip().strip("…").strip()
    return s if len(s) <= n else s[:n].rstrip("，,、；;：: ") + "…"


def build_draft(ctx) -> dict:
    """只从客户视角的卡片 + 档位拼草稿: 不读内部字段, 不写精确数值, 不写渠道和承运商名, 不写私有规则。"""
    card = render.for_role(ctx.final, "customer")
    p = ctx.profile
    word = tools.SEARCH_WORD.get(p.get("category"), p.get("category") or "货")
    dest = p.get("destination") or "海外"
    month = time.strftime("%Y 年 %-m 月", time.localtime())
    tags = ("带电、" if p.get("has_battery") else "") + ("加急" if p.get("urgent") else "不急")
    title = f"{word}发{dest}（{tags}）：一票货的渠道拆分和清关准备（{month}）"
    weight = safe_fields.bucket("weight_kg", p.get("weight_kg"))
    lines = [f"最近在规划一票{word}发{dest}的货" + (f"，货量 {weight}" if weight != "未知" else "") + f"，{tags}。"
             "把渠道怎么选、要准备哪些文件整理出来，给发同一条线的朋友参考。", ""]
    d = card.get("decision") or {}
    lines.append("一、渠道怎么选")
    sp = d.get("split")
    if sp:
        fm, sm = _mode_by_name(ctx, sp["fast"]) or "快线", _mode_by_name(ctx, sp["slow"]) or "慢线"
        lines.append(f"- 整票走快线超出预算，最后拆成两批：首批 {int(sp['fast_share'] * 100)}% 走{fm}"
                     f"（约 {sp['fast_days']} 天）先上架，其余走{sm}（约 {sp['slow_days']} 天）省运费。")
    elif d.get("channel"):
        lines.append(f"- 整票走{MODE_NAME.get(d['channel'].get('mode'), d['channel'].get('mode'))}"
                     f"（约 {d['channel'].get('days')} 天）。")
    cost, value = card.get("cost") or {}, p.get("value_usd") or 0
    fr = (cost.get("items") or {}).get("头程运费")
    if fr and value:
        lines.append(f"- 按货物申报价格算，头程运费大约占 {_pct(fr / value * 100)}%，"
                     f"加上关税等到岸总成本大约占 {_pct(cost.get('total_pct_of_value', 0))}%（税费按样例税率粗算）。")
    intel = card.get("intel") or {}
    cmp_ = intel.get("compare")
    if cmp_:
        lab = cmp_.get("by") or "海运段有查验或延误风险"
        lines.append(f"- 原本首批只放 {int(cmp_['without']['fast_share'] * 100)}%，看到知乎上几位答主都在说"
                     f"「{lab}」，把首批提到了 {int(cmp_['with']['fast_share'] * 100)}%，多花一点运费换上架时间。")
    customs = card.get("customs") or {}
    if customs:
        lines += ["", "二、要准备的文件"]
        for c in (customs.get("certs") or [])[:8]:
            lines.append("- " + re.sub(r"\s*[（(]必[）)]", "", c))
        note = (customs.get("risk_note") or "").strip()
        lines.append(f"- 查验风险按「{customs.get('inspection_risk', '中')}」准备" + (f"：{note}" if note else ""))
    if intel.get("adopted"):
        lines += ["", "三、参考了知乎上的这些经验"]
        for x in intel["adopted"][:4]:
            src = next((y for y in x["sources"] if y.get("quote") and y.get("quote") != y.get("title")), None)
            if src:
                who = f"答主 {src['author']}" if src.get("author") and src["author"] != "知乎用户" else "一位答主"
                lines.append(f"- {x['label']}：「{_cut(src['quote'])}」（{who}）")
            else:
                lines.append(f"- {x['label']}")
    # 只留社区经验带来的出运动作; "备齐资质"上面已经写了, "关检系统"是内部工具
    acts = [a for a in (d.get("next_actions") or [])
            if a and not a.startswith("出运前备齐") and "关检系统" not in a][:4]
    if acts:
        lines += ["", "四、出运前要做的"]
        lines += [f"- {a}" for a in acts]
    lines += ["", "以上是一票货的测算和准备思路，价格、时效和政策会变，具体以货代和海关的最新口径为准。"]
    return {"title": title, "body": "\n".join(lines)}


def _number_leaks(ctx, text: str) -> list:
    """精确数值（货值、重量、数量、预算）不能出现在草稿里; 档位文字（如 200–500kg）是公开口径, 先去掉再查。"""
    p, out = ctx.profile, []
    flat = text.replace(",", "")
    for kind, key in (("weight_kg", "weight_kg"), ("value_usd", "value_usd"), ("quantity", "quantity"),
                      ("budget_usd", "freight_budget_usd")):
        b = safe_fields.bucket(kind, p.get(key))
        if b != "未知":
            flat = flat.replace(b, " ")
    nums = {"货值": p.get("value_usd"), "重量": p.get("weight_kg"), "数量": p.get("quantity"),
            "运费预算": p.get("freight_budget_usd")}
    for k, v in nums.items():
        if not v:
            continue
        form = f"{int(v)}" if float(v).is_integer() else f"{v:g}"
        if len(form) >= 3 and re.search(rf"(?<![\d.]){re.escape(form)}(?![\d.])", flat):
            out.append(k)
    if re.search(r"[$￥¥€]\s?\d|\d\s?(美元|美金|元|欧元)", text):
        out.append("金额")
    return out


def related_questions(ctx, client=None, limit: int = 5) -> list:
    """适合回答的知乎问题: 先取这次情报里搜到的问题（最对口）, 再补知乎按主题推荐的待回答问题（过滤掉不相关的）。"""
    out, seen = [], set()
    for p in ctx.community_posts:
        u, t = p.get("question_url"), re.sub(r"\s*-\s*知乎\s*$", "", p.get("title") or "")
        if u and t and u not in seen and u.startswith("https://"):
            seen.add(u)
            out.append({"title": t, "url": u, "from": "这次查到的相关问题"})
    out = out[:3]
    client = client or tools.zhihu_client()
    dest = ctx.profile.get("destination") if ctx.profile.get("destination") in tools.DEST_ENUM else ""
    q = f"跨境物流 {dest}".strip()
    if client.enabled():
        try:
            ctx.gate.check({"query": q}, "zhihu", "zhihu_question_recommendations")
        except egress.EgressBlocked:
            return out
    res = client.recommend_questions(q, count=10)
    if res.ok:
        for it in res.items:
            u = it.question_url or ""
            if u and u not in seen and LOGI.search(it.title or "") and u.startswith("https://"):
                seen.add(u)
                out.append({"title": it.title, "url": u, "from": "知乎推荐的待回答问题"})
    return out[:limit]


def share_draft(ctx, client=None) -> dict:
    draft = build_draft(ctx)
    text = draft["title"] + "\n" + draft["body"]
    checks = []
    try:
        safe, rec = ctx.gate.check(draft, "zhihu_public", "share_draft")
    except egress.EgressBlocked:
        return {"blocked": True, "reason": "草稿里出现了机密（底价、返点、承运商或内部备注）, 已拦下, 不生成",
                "checks": [{"name": "机密", "ok": False}]}
    red = sum(rec.findings.values())
    found = pii.scan(text)
    leaks = _number_leaks(ctx, text)
    checks.append({"name": "底价、返点、承运商、内部备注", "ok": True, "detail": "0 处"})
    checks.append({"name": "客户信息（公司、联系人、电话、邮箱、单号…）", "ok": not found and not red,
                   "detail": f"{len(found) + red} 处" + ("，已替换成占位符" if red else "")})
    checks.append({"name": "精确货值、重量、数量、预算、金额", "ok": not leaks,
                   "detail": "只写档位和百分比" if not leaks else "出现了：" + "、".join(leaks)})
    if leaks:
        return {"blocked": True, "reason": "草稿里出现了精确数值, 不生成", "checks": checks}
    return {"blocked": False, "title": safe["title"], "body": safe["body"], "checks": checks,
            "questions": related_questions(ctx, client),
            "note": "草稿只用了公开口径的信息, 发不发、怎么改由你决定; 系统不会替你在知乎发帖。"}


# ---------------------------------------------------------------- 热点雷达
def radar(client=None, now=None) -> dict:
    now = time.time() if now is None else now
    with _lock:
        d = _radar["data"]
        # 取到了缓存 30 分钟; 取不到也记 5 分钟, 免得每次打开首页都去撞限流、耗额度
        if d is not None and now - _radar["at"] < (RADAR_TTL if d["status"] != "unavailable" else RADAR_RETRY):
            return d
    client = client or tools.zhihu_client()
    hot = client.hot_list(limit=30)
    data = {"status": "unavailable", "hot_total": 0, "hot": [], "chatter": [], "fetched_at": None}
    if hot.ok:
        data["status"] = "snapshot" if hot.source == "snapshot" else "ok"
        data["fetched_at"] = hot.fetched_at
        data["hot_total"] = len(hot.items)
        for i, it in enumerate(hot.items):
            tags = list(dict.fromkeys(TRADE.findall(it.title or "")))[:3]
            if not tags or not it.url.startswith("https://"):
                continue
            dests = [d for d in parser_agent.DESTINATIONS if d in f"{it.title} {it.snippet}"][:2]
            data["hot"].append({"rank": i + 1, "title": it.title, "url": it.url, "summary": it.snippet,
                                "tags": tags, "destinations": dests})
    else:
        data["reason"] = {"disabled": "未配置知乎开放平台密钥", "rate_limited": "热榜接口限流"}.get(hot.error, "热榜暂不可用")
    if len(data["hot"]) < 2:
        from src.intel import signals
        res = client.search("出口 关税 清关 新规", count=10, since=int(now) - 7 * 86400)
        if res.ok:
            for it in res.items:
                post = {"title": it.title, "body": it.body, "author": it.author, "badge": it.badge}
                if signals.is_promo(post) or signals.is_commercial(post) or not it.url.startswith("https://"):
                    continue
                data["chatter"].append({"title": re.sub(r"\s*-\s*知乎\s*$", "", it.title), "url": it.url,
                                        "author": it.author, "edited_at": it.edited_at})
            data["chatter"] = data["chatter"][:5]
            if data["status"] == "unavailable" and data["chatter"]:
                data["status"] = "chatter_only"
    with _lock:
        _radar["at"], _radar["data"] = now, data
    return data


def reset():
    """测试用: 清掉模块级缓存。"""
    with _lock:
        _zhida.update({"cache": {}, "day": None, "calls": 0, "client": None})
        _radar.update({"at": 0.0, "data": None})
