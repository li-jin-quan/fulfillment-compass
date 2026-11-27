"""
演示现场的小门卫。

路演就那几十分钟, 不搞注册登录那套重东西。四件事挡住白嫖:
  1. 口令: 评委扫二维码拿口令, 前端输一次存本地
  2. 限流: 单个 IP 一分钟有次数上限, 挡脚本狂刷
  3. 预算: LLM 一天调用封顶, 超了自动退回本地规则, 页面照出结果不报错
  4. 缓存: 同一个问题只问一次模型

全是内存态, 服务一重启归零 —— 正好, 一场演示一副干净牌。
"""
import hashlib
import os
import threading
import time
from collections import defaultdict, deque

PASSCODE = os.environ.get("DEMO_PASSCODE", "").strip()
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


def need_passcode():
    return bool(PASSCODE)


def passcode_ok(given):
    if not PASSCODE:
        return True
    return (given or "").strip() == PASSCODE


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
