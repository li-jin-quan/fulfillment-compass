"""
演示现场的小门卫 —— 企业级版。

闸门：
  0. 拼图: 本地出题, 缺口坐标只留服务端, 凭证绑定 IP + 一次性 + 90 秒过期
  1. 登录: 密码哈希校验, 服务端会话, 连续失败锁定
  2. 限流: 单 IP 每分钟滑动窗口
  3. 预算: LLM 每日调用封顶, 超了降级本地规则
  4. 缓存: 同输入只问一次模型

安全事件全部写 src/audit.py 的 JSON Lines 日志。
配置集中在 src/config.py, 生产缺配置直接拒绝启动。
"""
import base64
import hashlib
import io
import secrets
import threading
import time
from collections import defaultdict, deque

from src import audit, config, session

CFG = config.Config()
SESSION_TTL = CFG.session_max_hours * 3600
MAX_TEXT = 2000
MAX_FILE = 8 * 1024 * 1024

_lock = threading.Lock()
_hits = defaultdict(deque)
_day = time.strftime("%Y-%m-%d")
_llm_used = 0
_cache = {}
CACHE_MAX = 500
_captchas = {}      # id -> {"x", "exp", "ip"}
_vouchers = {}      # voucher -> {"exp", "ip"}
_fails = defaultdict(lambda: {"n": 0, "until": 0.0})
_captcha_hits = defaultdict(deque)

PW, PH = 48, 48
BG_W, BG_H = 300, 160


def need_login():
    return True


def need_captcha():
    return True


DEMO_USER = config.DEMO_USER


def demo_login(ip: str = "") -> tuple:
    """评委演示入口: 只发客户视角会话, 不走密码也不走拼图。

    返回 (token, 错误提示)。DEMO_OPEN 没开时一律拒绝, 免得线上一直敞着。
    所有评委共用 demo-visitor 这个用户名, 所以 max_sessions 放大到 200,
    免得三个评委同时点进来互相把对方踢下线。
    角色固定 customer: 内部接口(规则、审计、统计)照样 403。
    """
    if not CFG.demo_open:
        return None, "演示入口没有开启"
    ip = ip or "unknown"
    ok, msg = allow_request(ip)
    if not ok:
        return None, msg
    account = CFG.users.get(DEMO_USER) or {}
    token = session.issue(DEMO_USER, ip=ip, cfg=CFG, role="customer",
                          tier="demo", max_sessions=200,
                          cred=cred_fingerprint(account.get("hash", "")))
    audit.log("login", result="ok", ip=ip, user=DEMO_USER, reason="demo_entry")
    return token, ""


def password_ok(given: str) -> bool:
    return config.verify_password(given, CFG.password_hash)


def _fails_key(ip: str, username: str) -> str:
    return (ip or "unknown") + "|" + (username or "").strip().lower()


def login_locked(ip: str, username: str) -> tuple:
    """返回 (是否锁定, 剩余秒数)。"""
    key = _fails_key(ip, username)
    with _lock:
        rec = _fails[key]
        if rec["until"] > time.time():
            return True, int(rec["until"] - time.time()) + 1
        if rec["until"] and rec["until"] <= time.time():
            # 锁到期, 计数归零重新来
            rec["n"] = 0
            rec["until"] = 0.0
    return False, 0


def _fail(ip: str, username: str, reason: str):
    key = _fails_key(ip, username)
    with _lock:
        rec = _fails[key]
        rec["n"] += 1
        if rec["n"] >= CFG.login_max_fail:
            rec["until"] = time.time() + CFG.login_lock_min * 60
            rec["n"] = 0
            locked = True
        else:
            locked = False
        n = rec["n"]
    audit.log("login", result="fail", ip=ip, user=username,
              reason=reason, fail_count=n, locked=locked)
    return locked


def _reset_fails(ip: str, username: str):
    with _lock:
        _fails.pop(_fails_key(ip, username), None)


def login(username: str, password: str, voucher: str = None,
          ip: str = "", captcha_required: bool = True) -> tuple:
    """
    返回 (token, 错误提示)。token 为 None 时看 err 给前端说什么。
    顺序：锁定检查 -> 账号密码 -> 拼图凭证 -> 发会话。
    """
    username = (username or "").strip()
    ip = ip or "unknown"

    locked, left = login_locked(ip, username)
    if locked:
        return None, f"试错了太多次, {left} 秒后再来"

    account = CFG.users.get(username)
    # 账号不存在也照样算一次哈希, 不让响应时间泄露"这个账号存在"
    ok = config.verify_password(password, account["hash"] if account else CFG.password_hash)
    if not account or not ok:
        _fail(ip, username, "bad_credentials")
        return None, "账号或密码不对"

    if captcha_required:
        if not captcha_use(voucher, ip):
            _fail(ip, username, "bad_captcha")
            return None, "先拖开拼图"

    _reset_fails(ip, username)
    token = session.issue(username, ip, CFG, role=account["role"], tier=account["tier"],
                          max_sessions=account["max_sessions"], cred=cred_fingerprint(account["hash"]))
    audit.log("login", result="ok", ip=ip, user=username, role=account["role"], token=token)
    return token, ""


def logout(token: str, ip: str = "") -> bool:
    ok = session.revoke(token)
    audit.log("logout", result="ok" if ok else "fail", ip=ip, token=token)
    return ok


def session_ok(token: str) -> bool:
    return session.resolve(token, CFG) is not None


def cred_fingerprint(password_hash: str) -> str:
    """凭据指纹: 改密后旧会话对不上, 立即失效。只存哈希的哈希前缀, 还原不出任何东西。"""
    return hashlib.sha256(("cred|" + (password_hash or "")).encode("utf-8")).hexdigest()[:24]


def session_info(token: str):
    """有效会话返回 {"user", "role", "tier", ...}, 否则 None。
    角色和档位每次都按**当前**账号配置取: 账号被删、被改密, 旧会话立即作废; 被降权, 下一个请求就按新角色。"""
    info = session.resolve(token, CFG)
    if info is None:
        return None
    account = CFG.users.get(info["user"])
    if account is None or info.get("cred") != cred_fingerprint(account["hash"]):
        session.revoke(token)
        audit.log("session_revoked", result="ok", user=info["user"],
                  reason="account_removed" if account is None else "credential_changed")
        return None
    info["role"], info["tier"] = account["role"], account["tier"]
    info.pop("cred", None)
    return info


_runs_day = defaultdict(int)
_runs_date = {"d": time.strftime("%Y-%m-%d")}


def allow_run(ip: str) -> tuple:
    """每个 IP 每天能跑几次 agent（防止额度被刷穿）。"""
    with _lock:
        today = time.strftime("%Y-%m-%d")
        if _runs_date["d"] != today:
            _runs_date["d"] = today
            _runs_day.clear()
        k = ip or "unknown"
        if _runs_day[k] >= CFG.agent_runs_per_ip:
            audit.log("agent_quota", result="denied", ip=ip)
            return False, "今天这个网络的试用次数用完了, 明天再来"
        _runs_day[k] += 1
        return True, ""


def _png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _clean_locked():
    """只在拿锁的情况下调。"""
    now = time.time()
    for k in list(_captchas):
        if _captchas[k]["exp"] <= now:
            _captchas.pop(k, None)
    for k in list(_vouchers):
        if _vouchers[k]["exp"] <= now:
            _vouchers.pop(k, None)


def captcha_allowed(ip: str) -> bool:
    """出题也限流, 防止脚本无限拉图。"""
    now = time.time()
    with _lock:
        q = _captcha_hits[ip or "unknown"]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= CFG.captcha_ip_limit:
            return False
        q.append(now)
        return True


def captcha_new(ip: str = "") -> dict:
    """出一道滑块拼图。缺口横坐标只留服务端, 凭证后面绑同一个 IP。
    Pillow 在这里才导入: 命令行和本地流水线不需要装它。"""
    from PIL import Image, ImageDraw

    x = 24 + secrets.randbelow(BG_W - PW - 48)
    y = 14 + secrets.randbelow(BG_H - PH - 28)

    base = Image.new("RGB", (BG_W, BG_H))
    d = ImageDraw.Draw(base)
    for row in range(BG_H):
        t = row / BG_H
        d.line((0, row, BG_W, row),
               fill=(int(26 + 38 * t), int(50 + 52 * t), int(94 + 68 * t)))
    for _ in range(9):
        cx, cy = secrets.randbelow(BG_W), secrets.randbelow(BG_H)
        r = 8 + secrets.randbelow(24)
        col = (70 + secrets.randbelow(55), 90 + secrets.randbelow(60),
               120 + secrets.randbelow(70))
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
    for _ in range(5):
        x1, y1 = secrets.randbelow(BG_W), secrets.randbelow(BG_H)
        d.line((x1, y1, min(BG_W, x1 + 40 + secrets.randbelow(80)),
                min(BG_H, y1 + secrets.randbelow(40))),
               fill=(178, 200, 232), width=2)

    piece = base.crop((x, y, x + PW, y + PH)).convert("RGBA")
    mask = Image.new("L", (PW, PH), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, PW - 1, PH - 1), radius=9, fill=255)
    piece.putalpha(mask)
    d.rounded_rectangle((x, y, x + PW, y + PH), radius=9,
                        fill=(11, 17, 31), outline=(240, 246, 255), width=2)

    cid = secrets.token_hex(16)
    with _lock:
        _clean_locked()
        _captchas[cid] = {"x": x, "exp": time.time() + CFG.captcha_ttl, "ip": ip or "unknown"}
    return {
        "id": cid, "bg": _png(base), "piece": _png(piece),
        "y": y, "w": BG_W, "piece_w": PW, "ttl": CFG.captcha_ttl,
    }


def captcha_verify(cid: str, x, ip: str = "") -> tuple:
    """拖对了发凭证。题目不管对错都作废, 凭证绑 IP。"""
    try:
        x = int(x)
    except (TypeError, ValueError):
        x = -9999
    ip = ip or "unknown"
    with _lock:
        _clean_locked()
        chal = _captchas.pop(cid, None)
    if not chal or abs(x - chal["x"]) > 8:
        audit.log("captcha", result="fail", ip=ip, captcha=cid)
        return None, "没对上, 再来一张"
    if chal["ip"] != ip:
        audit.log("captcha", result="denied", ip=ip, captcha=cid,
                  reason="ip_mismatch")
        return None, "这张图不是给你的, 重新出题"

    voucher = secrets.token_urlsafe(24)
    with _lock:
        _vouchers[voucher] = {"exp": time.time() + CFG.captcha_ttl, "ip": ip}
    audit.log("captcha", result="ok", ip=ip, captcha=cid)
    return voucher, ""


def captcha_use(voucher: str, ip: str = "") -> bool:
    """登录时用掉凭证。一次性 + 必须同 IP。"""
    if not voucher:
        return False
    ip = ip or "unknown"
    with _lock:
        rec = _vouchers.pop(voucher, None)
    if not rec or rec["exp"] <= time.time() or rec["ip"] != ip:
        return False
    return True


def allow_request(ip: str) -> tuple:
    """一分钟滑动窗口。"""
    now = time.time()
    with _lock:
        q = _hits[ip or "unknown"]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= CFG.ip_limit:
            audit.log("rate_limit", result="denied", ip=ip)
            return False, "手别太快, 歇几秒再试"
        q.append(now)
        return True, ""


def _roll_day():
    global _day, _llm_used, _cache
    today = time.strftime("%Y-%m-%d")
    if today != _day:
        _day = today
        _llm_used = 0
        _cache.clear()


def take_llm_slot() -> bool:
    global _llm_used
    with _lock:
        _roll_day()
        if _llm_used >= CFG.llm_limit:
            return False
        _llm_used += 1
        return True


def cache_key(kind, payload):
    return hashlib.sha256((kind + "|" + payload).encode("utf-8")).hexdigest()


def cache_get(key):
    with _lock:
        return _cache.get(key)


def cache_set(key, value):
    with _lock:
        if len(_cache) >= CACHE_MAX:
            for k in list(_cache)[: CACHE_MAX // 2]:
                _cache.pop(k, None)
        _cache[key] = value


def usage() -> dict:
    with _lock:
        _roll_day()
        return {
            "llm_used": _llm_used,
            "llm_limit": CFG.llm_limit,
            "cache_size": len(_cache),
            "active_sessions": session.count_active(),
        }
