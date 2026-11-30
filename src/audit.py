"""
结构化审计日志。

安全事件必须留痕：谁、什么时候、从哪个 IP、干了什么、结果如何。
格式 JSON Lines, 一行一条, 直接 tail / 丢给 ELK 都能读。
明文密码、凭证、会话 token 一律不写；只写 token 前 8 位哈希用于对照。

落盘失败不能拖垮主流程 —— 但会往 stderr 打一条, 让运维看得到。
"""
import json
import os
import sys
import threading
import time

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = os.environ.get("AUDIT_LOG", os.path.join(_BASE, "data", "audit.log"))
_lock = threading.Lock()
_enabled = os.environ.get("AUDIT_DISABLE", "").lower() not in ("1", "true", "yes")


def _fingerprint(value: str) -> str:
    """只留可对照的短指纹, 不留原文。"""
    if not value:
        return ""
    import hashlib
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def log(event: str, result: str = "ok", **fields) -> None:
    """
    event:   login / logout / captcha / rate_limit / decision / auth_denied
    result:  ok / fail / denied / expired
    """
    if not _enabled:
        return
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        "event": event,
        "result": result,
    }
    for k, v in fields.items():
        if k.lower() in ("password", "token", "voucher", "secret"):
            rec[k] = _fingerprint(v)
        else:
            rec[k] = v
    line = json.dumps(rec, ensure_ascii=False)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with _lock:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:
        print(f"[audit] write failed: {e} {line}", file=sys.stderr, flush=True)


def tail(n: int = 20) -> list:
    """给排查用。返回最后 n 条解析后的 dict。"""
    try:
        with open(LOG_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()[-n:]
        return [json.loads(x) for x in lines if x.strip()]
    except Exception:
        return []
