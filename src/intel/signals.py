"""
知乎社区信号：把社区帖子变成受控的、只会收紧方案的决策信号。

为什么要这一层：知乎上有大量一线卖家、货代、报关行写的实战经验（美西港口查验潮、CPSC 电子申报强制、
CPNP 通报被扣……），比静态规则库更新得快。但社区内容可能过时、可能是物流公司软文、可能夹带指令,
所以不能让帖子原文直接改决策。这里的做法：

  1. 帖子先过滤：疑似提示词注入的整条丢掉；物流公司推广（公司名、报价、联系方式、"双清包税"之类）不计数;
     超过一年的不计数。
  2. 用本地术语库逐条匹配（CPSC、5H 查验、FCC-ID、UN38.3、CPNP、GPSR、301 附加税、甩柜塞港……）。
     命中只说明"这条帖子提到了这件事"，证据是命中的那句原话。
  3. 同一信号至少 2 个独立来源（不同作者; 问题下的回答接口不返回作者, 但知乎每人对同一问题只能答一次,
     所以按不同回答算）、至少一条是近 180 天的、至少一个来源不是机构号（物流 / 货代 / 认证机构的账号、
     正文里自称"我司""我们公司"的, 只能作佐证）, 才算"社区共识", 生效;
     否则列为"待印证", 只展示不生效。
  4. 生效后的效果全部来自术语库里写死的条目（加哪份资质、风险上调到几档、哪种运输方式加几天缓冲）,
     帖子原文一个字都不会进入效果。效果只能收紧：不放松硬过滤、不解封被拦的渠道、不改税率数字、不改 HS 编码。

接口：
    analyze(posts, profile, now) -> dict
        posts: [{"title","body","url","author","authority","edited_at","badge","source","question_url"}]
        返回 {"adopted": [信号], "pending": [信号], "filtered": {"injection","promo","stale"}, "used": 计数的帖子数}
        信号: {"id","label","effect","effect_text","sources":[来源], "n", "high_authority"}
        来源: {"title","url","author","authority","edited_at","quote","source"}
"""
import re

from src.privacy import injection

DAY = 86400
RECENT_DAYS = 180
STALE_DAYS = 365
MIN_SOURCES = 2
WHY_ONE = "仅 1 个来源，缺少交叉印证"
WHY_OLD = "找不到近半年的来源，可能已过时"
WHY_INSTITUTIONAL = "全是物流、货代等机构号在说，缺其他人印证"
EU = {"欧盟", "欧洲", "德国", "法国"}
RISK_ORDER = {"低": 0, "中": 1, "高": 2}
WIRELESS = {"耳机", "充电器", "LED灯具", "玩具", "手机配件", "锂电池"}

# 术语库。patterns 只决定"帖子提到了没有"; effect 是写死的, 和帖子内容无关。
TAXONOMY = [
    {"id": "ZH-CPSC", "label": "美国 CPSC 电子申报强制",
     "patterns": [r"CPSC", r"eFiling", r"e-?Filing", r"电子申报", r"(?<![A-Za-z])GCC(?![A-Za-z])", r"(?<![A-Za-z])CPC(?![A-Za-z])"],
     "dest": {"美国"},
     "effect": {"docs": ["CPSC 电子申报所需的 GCC / CPC 符合性证书"],
                "actions": ["出运前确认进口商已完成 CPSC 电子申报（eFiling）"]}},
    {"id": "ZH-US-INSPECT", "label": "美国口岸查验加严（5H/9H）",
     "patterns": [r"(?<![A-Za-z0-9])[1579]H(?![A-Za-z0-9])", r"查验率", r"开箱查验", r"查验潮", r"扣柜", r"查验(?:加严|收紧|从严)",
                  r"严查"],
     "dest": {"美国"},
     "effect": {"risk": "高", "add_days": {"海运专线": 3},
                "actions": ["单证与实物逐项核对一致，海运段预留查验滞港时间"]}},
    {"id": "ZH-FCC", "label": "无线产品需 FCC 认证",
     "patterns": [r"FCC\s?[-‑]?\s?ID", r"FCC\s?认证", r"FCC\s?SDoC"],
     "dest": {"美国"}, "cats": WIRELESS,
     "effect": {"docs": ["FCC 认证（带无线功能需 FCC ID）"]}},
    {"id": "ZH-BATTERY-DOCS", "label": "锂电池运输文件被严查",
     "patterns": [r"UN\s?38\.3", r"UN\s?348[01]", r"MSDS", r"危包证", r"运输条件鉴定", r"鉴定书"],
     "battery": True,
     "effect": {"docs": ["UN38.3 测试报告（确认版本有效、型号一致）", "MSDS"],
                "actions": ["核对 UN38.3 报告版本与电池型号、荷电状态说明"]}},
    {"id": "ZH-US-IOR", "label": "美国进口商（IOR / Bond）要真实",
     "patterns": [r"(?<![A-Za-z])IOR(?![A-Za-z])", r"挂靠", r"虚拟进口商", r"进口商(?:主体|资质)", r"(?<![A-Za-z])Bond(?![A-Za-z])"],
     "dest": {"美国"},
     "effect": {"risk": "中", "actions": ["确认真实进口商（IOR）与 Bond，不用挂靠清关"]}},
    {"id": "ZH-EU-CPNP", "label": "欧盟化妆品 CPNP / CPSR 被严查",
     "patterns": [r"CPNP", r"CPSR", r"欧盟责任人", r"(?<![A-Za-z])RP(?![A-Za-z])"],
     "dest": EU, "cats": {"化妆品"},
     "effect": {"risk": "高", "docs": ["CPNP 通报号", "CPSR 安全评估报告", "欧盟责任人(RP)信息"]}},
    {"id": "ZH-EU-EPR", "label": "欧盟 GPSR / EPR 注册前置",
     "patterns": [r"GPSR", r"包装法", r"WEEE", r"电池法", r"(?<![A-Za-z])EPR(?![A-Za-z])", r"生产者责任"],
     "dest": EU,
     "effect": {"docs": ["GPSR 欧盟责任人信息", "EPR 注册号（包装法；电子 / 带电另需 WEEE、电池法）"]}},
    {"id": "ZH-DUTY", "label": "美国附加关税近期有调整",
     "patterns": [r"(?<!\d)301(?!\d)", r"附加税", r"加征", r"对等关税"],
     "dest": {"美国"},
     "effect": {"duty_check": True,
                "actions": ["关税以最新税则为准：核实 301 附加税等加征是否适用"]}},
    {"id": "ZH-AD", "label": "同类产品有反倾销 / 反补贴税",
     "patterns": [r"反倾销", r"反补贴"], "mention_category": True,
     "effect": {"duty_check": True, "risk": "中",
                "actions": ["核实这类产品是否在反倾销 / 反补贴税令范围内"]}},
    {"id": "ZH-SEA-DELAY", "label": "海运船期延误 / 甩柜",
     "patterns": [r"甩柜", r"塞港", r"港口拥堵", r"限航", r"船期延误", r"跳港"],
     "effect": {"add_days": {"海运专线": 3}, "actions": ["海运段预留船期缓冲"]}},
]
for _t in TAXONOMY:
    _t["_re"] = [re.compile(p, re.IGNORECASE) for p in _t["patterns"]]

# 物流公司软文: 标题像广告, 或正文留联系方式
_PROMO_TITLE = re.compile(r"有限公司|一手庄|物流公司|国际物流[:：(（]|服务商|哪家好|哪家|推荐几家|测评|口碑|实力参考|靠谱|找.{0,4}货代|甄选")
_PROMO_BODY = re.compile(r"微信|(?<![A-Za-z])VX(?![A-Za-z])|加v|热线|联系电话|联系方式|免费咨询|欢迎咨询|私信获取|报价单")
# 物流、货代、认证检测机构的账号: 内容可以作佐证, 但一条信号至少要有一个非机构来源
_COMMERCIAL = re.compile(r"物流|货运|货代|供应链|国际|仓储|快递|专线|镖局|认证|检测|有限公司|集团|科技|跨境|外贸|通关|报关")
# 回答接口不给作者名: 正文里自称公司的也按机构号算
_SELF_PROMO = re.compile(r"我司|本司|本公司|我们公司|我们(?:这边|可以|提供|专注|专业做)|找我们|联系我们")
_SENT = re.compile(r"[^。！？!?\n；;]+[。！？!?；;]?")


def _risk_max(a: str, b: str) -> str:
    return a if RISK_ORDER.get(a, 0) >= RISK_ORDER.get(b, 0) else b


def applies(spec: dict, profile: dict) -> bool:
    if spec.get("dest") and profile.get("destination") not in spec["dest"]:
        return False
    if spec.get("battery") and not profile.get("has_battery"):
        return False
    if spec.get("cats") and profile.get("category") not in spec["cats"]:
        return False
    return True


def is_commercial(post: dict) -> bool:
    return bool(_COMMERCIAL.search(post.get("author") or "") or "机构号" in (post.get("badge") or "")
                or _SELF_PROMO.search(post.get("body") or ""))


def _category_words(cat: str) -> list:
    from src.agents import parser_agent
    words = [k for k, v in parser_agent.CATEGORY_HINTS.items() if v == cat and not k.isascii()]
    return words + ([cat] if cat else [])


def is_promo(post: dict) -> bool:
    return bool(_PROMO_TITLE.search(post.get("title") or "") or _PROMO_BODY.search(post.get("body") or ""))


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]+")


_LIST_MARK = re.compile(r"^(?:[\d一二三四五六七八九十]{1,2}[.、．)）]|[（(][\d一二三四五六七八九十]{1,2}[)）]|[-•·*])\s*")


def _question_id(post: dict) -> str:
    m = re.search(r"zhihu\.com/question/(\d+)", f"{post.get('question_url') or ''} {post.get('url') or ''}")
    return m.group(1) if m else ""


def _quote(text: str, rx) -> str:
    text = re.sub(r"[ \t\u3000]{2,}", " ", _EMOJI.sub("", text or ""))
    for m in _SENT.finditer(text):
        s = _LIST_MARK.sub("", m.group(0).strip())
        hit = rx.search(s)
        if hit:
            if len(s) <= 80:
                return s
            a = max(0, hit.start() - 30)
            return ("…" if a else "") + s[a:a + 78] + "…"
    return ""


def _canon(url: str) -> str:
    """同一条内容从不同接口回来, 链接可能带不同的跟踪参数、走不同路径（/answer/1 和 /question/2/answer/1）:
    去掉查询参数和锚点, 回答统一按回答 ID 比。"""
    u = re.sub(r"[?#].*$", "", (url or "").strip()).rstrip("/")
    m = re.search(r"zhihu\.com/(?:question/\d+/)?answer/(\d+)$", u)
    return "answer:" + m.group(1) if m else u


def _merge_same(posts) -> list:
    """同一条内容的几份（搜索摘要 + 问题回答正文）合成一份再判断: 正文拼起来, 作者、时间等取有值的那份。"""
    merged, order = {}, []
    for i, p in enumerate(posts or []):
        k = _canon(p.get("url")) or f"#{i}"
        if k not in merged:
            merged[k] = dict(p)
            order.append(k)
            continue
        m = merged[k]
        body = (p.get("body") or "").strip()
        if body and body not in (m.get("body") or ""):
            m["body"] = ((m.get("body") or "") + "\n" + body).strip()
        for f in ("author", "badge", "authority", "title", "question_url"):
            if not m.get(f) and p.get(f):
                m[f] = p[f]
        m["edited_at"] = max(m.get("edited_at") or 0, p.get("edited_at") or 0)
    return [merged[k] for k in order]


def _key(post: dict) -> str:
    a = (post.get("author") or "").strip()
    return "a:" + a if a and a != "知乎用户" else "u:" + _canon(post.get("url"))


def effect_text(effect: dict) -> list:
    out = []
    if effect.get("risk"):
        out.append(f"查验风险至少按「{effect['risk']}」")
    for mode, n in (effect.get("add_days") or {}).items():
        out.append(f"{mode.replace('专线', '')}段时效 +{n} 天缓冲")
    for d in effect.get("docs") or []:
        out.append("补资质：" + d)
    if effect.get("duty_check"):
        out.append("关税标为待核实")
    return out


def analyze(posts, profile: dict, now: float) -> dict:
    filtered = {"injection": 0, "promo": 0, "stale": 0}
    kept = []
    for p in _merge_same(posts):
        text = f"{p.get('title') or ''}\n{p.get('body') or ''}"
        if injection.detect(text):
            filtered["injection"] += 1
            continue
        if is_promo(p):
            filtered["promo"] += 1
            continue
        t = p.get("edited_at") or 0
        if t and now - t > STALE_DAYS * DAY:
            filtered["stale"] += 1
            continue
        kept.append(p)

    adopted, pending = [], []
    cat_words = _category_words(profile.get("category") or "")
    for spec in TAXONOMY:
        if not applies(spec, profile):
            continue
        srcs, keys = [], set()
        for p in kept:
            title, body = p.get("title") or "", p.get("body") or ""
            text = f"{title}\n{body}"
            rx = next((r for r in spec["_re"] if r.search(body)), None)
            k = _key(p)
            if rx is None:
                rx = next((r for r in spec["_re"] if r.search(title)), None)
                if rx is None:
                    continue
                # 回答的标题是提问者写的问题, 同一问题下的回答共用它: 只命中标题的, 整个问题只算一个来源
                q = _question_id(p)
                if q:
                    k = "q:" + q
            if spec.get("mention_category") and not any(w and w in text for w in cat_words):
                continue
            if k in keys:
                continue
            keys.add(k)
            srcs.append({"title": _clean_title(title), "url": p.get("url") or "",
                         "author": p.get("author") or "", "authority": p.get("authority") or "",
                         "edited_at": p.get("edited_at") or 0, "badge": p.get("badge") or "",
                         "quote": _quote(body, rx) or _quote(title, rx),
                         "source": p.get("source") or "search", "commercial": is_commercial(p)})
        if not srcs:
            continue
        srcs.sort(key=lambda s: (-(int(s["authority"]) if str(s["authority"]).isdigit() else 0), -s["edited_at"]))
        recent = any(s["edited_at"] and now - s["edited_at"] <= RECENT_DAYS * DAY for s in srcs)
        personal = sum(1 for s in srcs if not s["commercial"])
        # 展示时非机构、署了名的排前面, 再优先完整的一句话（不是从中间截出来的）
        srcs.sort(key=lambda s: (s["commercial"], not s["author"], s["quote"].startswith("…") or s["quote"].endswith("…")))
        sig = {"id": spec["id"], "label": spec["label"], "effect": spec["effect"],
               "effect_text": effect_text(spec["effect"]), "n": len(srcs), "personal": personal,
               "sources": srcs[:3],
               "high_authority": any(str(s["authority"]) in ("3", "4") for s in srcs), "recent": recent}
        ok = len(srcs) >= MIN_SOURCES and recent and personal >= 1
        if not ok:
            sig["why_pending"] = (WHY_ONE if len(srcs) < MIN_SOURCES else
                                  WHY_OLD if not recent else WHY_INSTITUTIONAL)
        (adopted if ok else pending).append(sig)
    return {"adopted": adopted, "pending": pending, "filtered": filtered, "used": len(kept)}


def _clean_title(t: str) -> str:
    return re.sub(r"\s*-\s*知乎\s*$", "", t).strip()


def merged_effect(signals: list) -> dict:
    """多条生效信号合并成一份效果: 风险取最高, 资质和下一步去重, 同一运输方式的缓冲取最大（不叠加）。"""
    out = {"risk": "", "docs": [], "add_days": {}, "actions": [], "duty_check": False}
    for s in signals:
        e = s["effect"]
        if e.get("risk"):
            out["risk"] = _risk_max(e["risk"], out["risk"]) if out["risk"] else e["risk"]
        for d in e.get("docs") or []:
            if d not in out["docs"]:
                out["docs"].append(d)
        for a in e.get("actions") or []:
            if a not in out["actions"]:
                out["actions"].append(a)
        for m, n in (e.get("add_days") or {}).items():
            out["add_days"][m] = max(out["add_days"].get(m, 0), int(n))
        out["duty_check"] = out["duty_check"] or bool(e.get("duty_check"))
    return out


def raise_risk(current: str, target: str) -> str:
    """只上调不下调。"""
    if not target:
        return current
    return target if RISK_ORDER.get(target, 0) > RISK_ORDER.get(current, -1) else current
