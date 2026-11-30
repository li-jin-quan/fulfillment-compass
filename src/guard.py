"""
演示现场的小门卫。

四件事挡住白嫖：
  1. 账号密码登录: admin / 演示密码, 登录换 token, 后面带 token 走
  2. 限流: 单个 IP 一分钟有次数上限, 挡脚本狂刷
  3. 预算: LLM 一天调用封顶, 超了自动退回本地规则, 页面照出结果不报错
  4. 缓存: 同一个问题只问一次模型

全是内存态, 服务一重启归零 —— 正好, 一场演示一副干净牌。
密码不写明文进仓库, 存的是 PBKDF2 哈希; 想换密码用 ADMIN_PASSWORD 环境变量。
"""
import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque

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
MAX_TEXT = 2000
MAX_FILE = 8 * 1024 * 1024

_lock = threading.Lock()
_hits = defaultdict(deque)
_day = time.strftime("%Y-%m-%d")
_llm_used = 0
_cache = {}
CACHE_MAX = 500


def need_login():
    """页面据此决定要不要把登录框亮出来。现在公网上跑一律要登录。"""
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


def login(username, password):
    """账号密码对了发 token, 不对返回 None。"""
    if (username or "").strip() != ADMIN_USER:
        return None
    if not _password_ok(password):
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
