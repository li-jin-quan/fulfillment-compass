"""
演示现场的小门卫。

五件事挡住白嫖：
  0. 拼图: 登录前先把滑块拖到缺口, 挡脚本直接撞登录接口
  1. 账号密码登录: admin / 演示密码, 登录换 token, 后面带 token 走
  2. 限流: 单个 IP 一分钟有次数上限, 挡脚本狂刷
  3. 预算: LLM 一天调用封顶, 超了自动退回本地规则, 页面照出结果不报错
  4. 缓存: 同一个问题只问一次模型

全是内存态, 服务一重启归零 —— 正好, 一场演示一副干净牌。
密码不写明文进仓库, 存的是 PBKDF2 哈希; 想换密码用 ADMIN_PASSWORD 环境变量。
拼图也是本地生成的, 断网能用, 缺口 x 只留在服务端。
"""
import base64
import hashlib
import hmac
import io
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from PIL import Image, ImageDraw

ADMIN_USER = os.environ.get("ADMIN_USER", "admin").strip() or "admin"
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

# 默认演示密码的哈希, 原文不进公开仓库。
# 想换成自己的密码: 环境变量 ADMIN_PASSWORD=新密码, 不用动代码。
_PW_SALT = "fc-demo-2026"
_PW_HASH = "6101701a892b1831e6aa266f516191fb8372b21f9de813ff364b7f1691ecca5b"

SESSION_SECRET = os.environ.get("SESSION_SECRET") or secrets.token_hex(32)
SESSION_TTL = 8 * 3600  # 登录一次管 8 小时, 路演够了

IP_LIMIT = int(os.environ.get("DEMO_IP_LIMIT", "8"))
LLM_LIMIT = int(os.environ.get("LLM_DAILY_LIMIT", "60"))
CAPTCHA_TTL = 300  # 拼图题 5 分钟过期
MAX_TEXT = 2000
MAX_FILE = 8 * 1024 * 1024

_lock = threading.Lock()
_hits = defaultdict(deque)
_day = time.strftime("%Y-%m-%d")
_llm_used = 0
_cache = {}
CACHE_MAX = 500
_captchas = {}   # id -> {"x": 缺口横坐标, "exp": 过期时间}
_vouchers = {}   # 解锁凭证 -> 过期时间, 一次性

PW, PH = 48, 48      # 拼图块大小
BG_W, BG_H = 300, 160


def need_login():
    """页面据此决定要不要把登录框亮出来。现在公网上跑一律要登录。"""
    return True


def need_captcha():
    return True


def _password_ok(given):
    given = given or ""
    if ADMIN_PASSWORD:
        return hmac.compare_digest(given, ADMIN_PASSWORD)
    digest = hashlib.pbkdf2_hmac("sha256", given.encode("utf-8"),
                                 _PW_SALT.encode("utf-8"), 120000).hex()
    return hmac.compare_digest(digest, _PW_HASH)


def _sign(user):
    exp = str(int(time.time()) + SESSION_TTL)
    body = (user + "|" + exp).encode("utf-8")
    sig = hmac.new(SESSION_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(body + b"|" + sig.encode()).decode("ascii").rstrip("=")


def login(username, password, voucher=None):
    """账号密码对了、拼图也解锁了, 才发 token。"""
    if (username or "").strip() != ADMIN_USER:
        return None
    if not _password_ok(password):
        return None
    if need_captcha() and not captcha_use(voucher):
        return None
    return _sign(ADMIN_USER)


def session_ok(token):
    """token 校验: 签名对 + 没过期。"""
    if not token:
        return False
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        user, exp, sig = raw.decode("utf-8").split("|", 2)
    except Exception:
        return False
    body = (user + "|" + exp).encode("utf-8")
    expect = hmac.new(SESSION_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expect):
        return False
    try:
        return user == ADMIN_USER and int(exp) > time.time()
    except ValueError:
        return False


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
        if _vouchers[k] <= now:
            _vouchers.pop(k, None)


def captcha_new():
    """出一道滑块拼图。缺口横坐标只留服务端, 前端拿到的是图和块。"""
    x = 24 + secrets.randbelow(BG_W - PW - 48)
    y = 14 + secrets.randbelow(BG_H - PH - 28)

    base = Image.new("RGB", (BG_W, BG_H))
    d = ImageDraw.Draw(base)
    for row in range(BG_H):
        t = row / BG_H
        d.line((0, row, BG_W, row),
               fill=(int(26 + 38 * t), int(50 + 52 * t), int(94 + 68 * t)))
    # 随机圆点和斜线, 让缺口不那么好认
    for _ in range(7):
        cx, cy = secrets.randbelow(BG_W), secrets.randbelow(BG_H)
        r = 8 + secrets.randbelow(24)
        col = (70 + secrets.randbelow(55), 90 + secrets.randbelow(60),
               120 + secrets.randbelow(70))
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
    for _ in range(4):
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

    cid = secrets.token_hex(12)
    with _lock:
        _clean_locked()
        _captchas[cid] = {"x": x, "exp": time.time() + CAPTCHA_TTL}
    return {
        "id": cid, "bg": _png(base), "piece": _png(piece),
        "y": y, "w": BG_W, "piece_w": PW, "ttl": CAPTCHA_TTL,
    }


def captcha_verify(cid, x):
    """拖对了发一次性凭证。题目不管对错都作废, 挡暴力试。"""
    try:
        x = int(x)
    except (TypeError, ValueError):
        x = -9999
    with _lock:
        _clean_locked()
        chal = _captchas.pop(cid, None)
    if not chal or abs(x - chal["x"]) > 10:
        return None
    voucher = secrets.token_urlsafe(24)
    with _lock:
        _vouchers[voucher] = time.time() + CAPTCHA_TTL
    return voucher


def captcha_use(voucher):
    """登录时用掉凭证, 一次性的。"""
    if not voucher:
        return False
    with _lock:
        exp = _vouchers.pop(voucher, None)
    return bool(exp and exp > time.time())


def allow_request(ip):
    """一分钟滑动窗口, 返回 (过不过, 提示)。"""
    now = time.time()
    with _lock:
        q = _hits[ip or "unknown"]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= IP_LIMIT:
            return False, "手别太快, 歇几秒再试"
        q.append(now)
        return True, ""


def _roll_day():
    """只在拿锁的情况下调。"""
    global _day, _llm_used, _cache
    today = time.strftime("%Y-%m-%d")
    if today != _day:
        _day = today
        _llm_used = 0
        _cache.clear()


def take_llm_slot():
    """给模型调用发号。没号就 False, 上层自己走规则兜底。"""
    global _llm_used
    with _lock:
        _roll_day()
        if _llm_used >= LLM_LIMIT:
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


def usage():
    with _lock:
        _roll_day()
        return {
            "llm_used": _llm_used,
            "llm_limit": LLM_LIMIT,
            "cache_size": len(_cache),
        }
