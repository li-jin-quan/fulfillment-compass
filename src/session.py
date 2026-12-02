"""
服务端会话表。

为什么要换掉无状态 token：
  - 无状态 token 发出去就收不回来, 泄露了只能等它自己过期
  - 服务端存会话才能做登出、踢人、改密后全端失效
  - 只存 token 的哈希, 库被拖走也还原不出可用会话

两张超时：
  - 闲置超时: 30 分钟没人用就失效
  - 绝对超时: 8 小时到点必失效, 不管你多活跃
"""
import hashlib
import os
import secrets
import sqlite3
import threading
import time

from src import config

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("SESSIONS_DB", os.path.join(_BASE, "data", "sessions.db"))
_lock = threading.Lock()


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def init_db():
    with _lock:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash  TEXT PRIMARY KEY,
                    user        TEXT NOT NULL,
                    ip          TEXT,
                    created_at  REAL NOT NULL,
                    last_seen   REAL NOT NULL,
                    expires_at  REAL NOT NULL,
                    revoked     INTEGER NOT NULL DEFAULT 0,
                    role        TEXT NOT NULL DEFAULT 'internal',
                    tier        TEXT NOT NULL DEFAULT 'standard',
                    cred        TEXT NOT NULL DEFAULT ''
                )
            """)
            # 老库升级: 补 role / tier 两列
            cols = {r[1] for r in c.execute("PRAGMA table_info(sessions)").fetchall()}
            if "role" not in cols:
                c.execute("ALTER TABLE sessions ADD COLUMN role TEXT NOT NULL DEFAULT 'internal'")
            if "tier" not in cols:
                c.execute("ALTER TABLE sessions ADD COLUMN tier TEXT NOT NULL DEFAULT 'standard'")
            if "cred" not in cols:
                c.execute("ALTER TABLE sessions ADD COLUMN cred TEXT NOT NULL DEFAULT ''")
            c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_exp ON sessions(expires_at)")


def issue(user: str, ip: str = "", cfg: config.Config = None, role: str = "internal",
          tier: str = "standard", max_sessions: int = 1, cred: str = "") -> str:
    """登录成功发一个新 token（每次都是新 token, 防会话固定）。
    同一账号同时在线超过 max_sessions 个时, 最早的那些作废。
    多位评委共用一个测试账号时把 max_sessions 调大, 就不会互相踢下线。"""
    cfg = cfg or config.Config()
    token = secrets.token_urlsafe(32)
    now = time.time()
    keep = max(1, int(max_sessions)) - 1
    with _lock:
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            alive = [r[0] for r in c.execute(
                "SELECT token_hash FROM sessions WHERE user=? AND revoked=0 AND expires_at>? "
                "ORDER BY created_at DESC", (user, now)).fetchall()]
            for h in alive[keep:]:
                c.execute("UPDATE sessions SET revoked=1 WHERE token_hash=?", (h,))
            c.execute(
                """INSERT INTO sessions
                   (token_hash, user, ip, created_at, last_seen, expires_at, revoked, role, tier, cred)
                   VALUES (?,?,?,?,?,?,0,?,?,?)""",
                (_fingerprint(token), user, ip, now, now,
                 now + cfg.session_max_hours * 3600, role, tier, cred),
            )
    return token


def resolve(token: str, cfg: config.Config = None) -> dict | None:
    """校验会话并滑动续期。返回会话信息, 无效返回 None。"""
    if not token:
        return None
    cfg = cfg or config.Config()
    now = time.time()
    idle_cut = now - cfg.session_idle_min * 60
    with _lock:
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            row = c.execute(
                """SELECT user, ip, created_at, last_seen, expires_at, role, tier, cred
                   FROM sessions
                   WHERE token_hash=? AND revoked=0 AND expires_at>? AND last_seen>?""",
                (_fingerprint(token), now, idle_cut),
            ).fetchone()
            if not row:
                return None
            c.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?",
                      (now, _fingerprint(token)))
    return {
        "user": row[0], "ip": row[1],
        "created_at": row[2], "last_seen": row[3], "expires_at": row[4],
        "role": row[5] or "internal", "tier": row[6] or "standard", "cred": row[7] or "",
    }


def revoke(token: str) -> bool:
    """登出。返回是否真的撤销了（False 表示本来就没这条会话）。"""
    if not token:
        return False
    with _lock:
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            cur = c.execute(
                "UPDATE sessions SET revoked=1 WHERE token_hash=? AND revoked=0",
                (_fingerprint(token),),
            )
            return cur.rowcount > 0


def revoke_user(user: str) -> int:
    """改密 / 踢人时把某用户所有会话打掉。"""
    with _lock:
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            cur = c.execute(
                "UPDATE sessions SET revoked=1 WHERE user=? AND revoked=0", (user,))
            return cur.rowcount


def cleanup() -> int:
    """清掉过期记录, 启动时和每小时各跑一次就够。"""
    now = time.time()
    with _lock:
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            cur = c.execute("DELETE FROM sessions WHERE expires_at<? OR revoked=1", (now,))
            return cur.rowcount


def count_active() -> int:
    now = time.time()
    try:
        with sqlite3.connect(DB_PATH, timeout=10) as c:
            return c.execute(
                "SELECT COUNT(*) FROM sessions WHERE revoked=0 AND expires_at>?",
                (now,)).fetchone()[0]
    except Exception:
        return 0
