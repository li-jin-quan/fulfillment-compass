"""
私有知识库：渠道账本 + 规则本。

为什么单独一层：
  - 底价、返点、承运商真名、规则内部备注是商业机密。它们只在本地参与计算,
    模型拿到的永远是代号、相对指数和原因码（见 src/agent/tools.py）。
  - 规则要能随时改、立刻生效: 文件改了按修改时间自动重载; 内部账号在页面上开关规则
    走内存覆盖层（部署平台没有数据库也能用）。
  - 每次 agent 运行开始时取一个不可变快照, 整次运行绑定同一个版本号,
    中途有人改规则也不会前后两步读到不同的知识。

快照还负责告诉出站口"什么绝不能出去": 金丝雀串、承运商真名、内部备注、底价和返点数值。
"""
import copy
import hashlib
import json
import os
import threading
from dataclasses import dataclass, field
from datetime import date

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PUBLIC_CHANNELS = os.path.join(_BASE, "data", "channels.json")
PRIVATE_DIR = os.environ.get("PRIVATE_KB_DIR", os.path.join(_BASE, "data", "private"))
BOOK = os.path.join(PRIVATE_DIR, "channel_book.json")
RULES = os.path.join(PRIVATE_DIR, "rules.json")

_lock = threading.Lock()
_cache = {"mtimes": None, "book": None, "rules": None, "public": None}
_overlay = {}  # rule_id -> enabled（内存覆盖层, 重启归零回到文件里的设置）


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _load_locked():
    mt = (_mtime(PUBLIC_CHANNELS), _mtime(BOOK), _mtime(RULES))
    if _cache["mtimes"] != mt:
        _cache["public"] = _read(PUBLIC_CHANNELS, {"channels": []})["channels"]
        _cache["book"] = _read(BOOK, {"version": "none", "channels": {}, "private_channels": [], "tiers": {}})
        _cache["rules"] = _read(RULES, {"version": "none", "rules": []})
        _cache["mtimes"] = mt


@dataclass(frozen=True)
class RuleHit:
    id: str
    title: str
    public_message: str
    internal_note: str
    effect: dict


@dataclass
class Snapshot:
    version: str
    channels: list          # 公开渠道 + 私有渠道合并; 私有字段放在 "_private" 里
    rules: list             # 含覆盖层之后的 enabled
    tiers: dict
    canary: str
    today: date = field(default_factory=date.today)

    # ---------- 规则 ----------
    def active_rules(self) -> list:
        out = []
        for r in self.rules:
            if not r.get("enabled"):
                continue
            try:
                start = date.fromisoformat(r.get("effective_from", "1970-01-01"))
                end = date.fromisoformat(r.get("effective_to", "9999-12-31"))
            except ValueError:
                continue
            if start <= self.today <= end:
                out.append(r)
        return out

    @staticmethod
    def _match(when: dict, profile: dict, channel: dict = None) -> bool:
        if "has_battery" in when and bool(profile.get("has_battery")) != bool(when["has_battery"]):
            return False
        if "urgent" in when and bool(profile.get("urgent")) != bool(when["urgent"]):
            return False
        if "destination" in when and profile.get("destination") not in when["destination"]:
            return False
        if "category" in when and profile.get("category") not in when["category"]:
            return False
        w = profile.get("weight_kg") or 0
        if "weight_kg_min" in when and w < when["weight_kg_min"]:
            return False
        if "weight_kg_max" in when and w > when["weight_kg_max"]:
            return False
        if "channel_ids" in when or "channel_modes" in when:
            if channel is None:
                return False
            internal_id = (channel.get("_private") or {}).get("internal_id")
            if "channel_ids" in when and channel["id"] not in when["channel_ids"] \
                    and internal_id not in when["channel_ids"]:
                return False
            if "channel_modes" in when and channel["mode"] not in when["channel_modes"]:
                return False
        return True

    def shipment_hits(self, profile: dict) -> list:
        """与具体渠道无关的规则（合规、单证）。"""
        return [self._hit(r) for r in self.active_rules()
                if "channel_ids" not in r["when"] and "channel_modes" not in r["when"]
                and self._match(r["when"], profile)]

    def channel_hits(self, profile: dict, channel: dict) -> list:
        return [self._hit(r) for r in self.active_rules()
                if ("channel_ids" in r["when"] or "channel_modes" in r["when"])
                and self._match(r["when"], profile, channel)]

    @staticmethod
    def _hit(r) -> RuleHit:
        return RuleHit(r["id"], r.get("title", ""), r.get("public_message", ""),
                       r.get("internal_note", ""), dict(r.get("effect", {})))

    def apply_channels(self, profile: dict) -> tuple:
        """规则作用到渠道上: 返回 (可用渠道[带规则调整], 被拦下的 [(渠道, [RuleHit])], {渠道id: [RuleHit]})。"""
        usable, blocked, hits_by = [], [], {}
        for ch in self.channels:
            hits = self.channel_hits(profile, ch)
            hits_by[ch["id"]] = hits
            if any(h.effect.get("block") for h in hits):
                blocked.append((ch, hits))
                continue
            c = copy.deepcopy(ch)
            for h in hits:
                if h.effect.get("add_days"):
                    c["days_min"] += int(h.effect["add_days"])
                    c["days_max"] += int(h.effect["add_days"])
                if h.effect.get("price_factor"):
                    f = float(h.effect["price_factor"])
                    c["rate_per_kg"] = round(c["rate_per_kg"] * f, 4)
                    if c.get("_private"):
                        c["_private"]["base_cost_per_kg"] = round(c["_private"]["base_cost_per_kg"] * f, 4)
            usable.append(c)
        return usable, blocked, hits_by

    # ---------- 机密清单（给出站口） ----------
    def secret_strings(self) -> list:
        out = [self.canary]
        for ch in self.channels:
            p = ch.get("_private") or {}
            out += [p.get("carrier", ""), p.get("internal_note", ""), p.get("internal_id", "")]
        for r in self.rules:
            out.append(r.get("internal_note", ""))
        # 下限只能到 2: 承运商真名里 UPS / DHL / SF / EMS 都是 2-3 个字,
        # 以前写 >=4 会把它们静默丢掉, 私有库一加短名这条机密就绕过整个出站口。
        # 误判方向是"多拦一次"（出站口会挡下并留痕）, 比漏发一次安全。
        return [s for s in out if s and len(s) >= 2]

    def secret_numbers(self) -> list:
        nums = []
        for ch in self.channels:
            p = ch.get("_private") or {}
            for k in ("base_cost_per_kg", "carrier_rebate_pct"):
                if p.get(k):
                    nums.append(float(p[k]))
        for t in self.tiers.values():
            if t.get("client_rebate_pct"):
                nums.append(float(t["client_rebate_pct"]))
        return nums

    # ---------- 价格与毛利（只在本地） ----------
    def economics(self, channel: dict, weight_kg: float, tier: str = "standard") -> dict:
        p = channel.get("_private") or {}
        price = round(channel["rate_per_kg"] * weight_kg, 2)
        cost = round(p.get("base_cost_per_kg", channel["rate_per_kg"]) * weight_kg, 2)
        carrier_rebate = round(cost * p.get("carrier_rebate_pct", 0.0), 2)
        client_rebate = round(price * self.tiers.get(tier, {}).get("client_rebate_pct", 0.0), 2)
        margin = round(price - client_rebate - (cost - carrier_rebate), 2)
        return {
            "price_usd": price,
            "base_cost_usd": cost,
            "carrier_rebate_usd": carrier_rebate,
            "client_rebate_usd": client_rebate,
            "gross_margin_usd": margin,
            "margin_pct": round(margin / price * 100, 1) if price else 0.0,
            "carrier": p.get("carrier", ""),
            "internal_id": p.get("internal_id", ""),
            "internal_note": p.get("internal_note", ""),
        }


def snapshot(today: date = None) -> Snapshot:
    with _lock:
        _load_locked()
        book = copy.deepcopy(_cache["book"])
        rules_doc = copy.deepcopy(_cache["rules"])
        public = copy.deepcopy(_cache["public"])
        overlay = dict(_overlay)
    channels = []
    priv = book.get("channels", {})
    for ch in public:
        c = dict(ch)
        if ch["id"] in priv:
            c["_private"] = dict(priv[ch["id"]])
        channels.append(c)
    for i, pc in enumerate(book.get("private_channels", [])):
        # 私有渠道对外（客户、模型）只用审核过的 public_name; 内部编号和其余私有字段只在 _private 里
        c = {k: v for k, v in pc.items()
             if k not in ("id", "public_name", "carrier", "base_cost_per_kg", "carrier_rebate_pct", "internal_note")}
        # 没写对外名称时用通用别名, 绝不退回内部编号
        c["id"] = pc.get("public_name") or f"协议渠道-{i + 1}"
        c["_private"] = {k: pc[k] for k in ("carrier", "base_cost_per_kg", "carrier_rebate_pct", "internal_note")
                         if k in pc}
        c["_private"]["internal_id"] = pc["id"]
        c["private_channel"] = True
        channels.append(c)
    rules = rules_doc.get("rules", [])
    for r in rules:
        if r["id"] in overlay:
            r["enabled"] = overlay[r["id"]]
    ov = json.dumps(sorted(overlay.items()), ensure_ascii=False)
    version = "%s/%s/%s" % (book.get("version", "none"), rules_doc.get("version", "none"),
                            hashlib.sha256(ov.encode()).hexdigest()[:6])
    return Snapshot(version=version, channels=channels, rules=rules, tiers=book.get("tiers", {}),
                    canary=book.get("canary", ""), today=today or date.today())


def set_rule_enabled(rule_id: str, enabled: bool) -> bool:
    """内部账号开关规则（内存覆盖层）。规则不存在返回 False。"""
    with _lock:
        _load_locked()
        ids = {r["id"] for r in _cache["rules"].get("rules", [])}
        if rule_id not in ids:
            return False
        _overlay[rule_id] = bool(enabled)
        return True


def reset_overlay():
    with _lock:
        _overlay.clear()


def rules_view(internal: bool, today: date = None) -> list:
    """给页面的规则列表。客户看不到内部备注; 这个接口本身也只开放给内部账号。"""
    snap = snapshot(today)
    active = {r["id"] for r in snap.active_rules()}
    out = []
    for r in snap.rules:
        row = {"id": r["id"], "title": r.get("title", ""), "enabled": bool(r.get("enabled")),
               "active": r["id"] in active, "effective_from": r.get("effective_from"),
               "effective_to": r.get("effective_to"), "public_message": r.get("public_message", ""),
               "effect": r.get("effect", {})}
        if internal:
            row["internal_note"] = r.get("internal_note", "")
        out.append(row)
    return out
