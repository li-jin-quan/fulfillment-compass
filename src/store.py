"""
决策落库：每一次「一句话/一份文件 → 决策卡」都留痕。

为什么要有这个：
  1. 评委问"跑了多少次、准不准" —— 有真实数据, 不是嘴说
  2. 复盘哪类货最容易触发规则兜底 —— 知道下一步该补哪个样本
  3. 演示现场关掉重开, 历史还在 —— 显得像个真系统

用 SQLite 标准库, 不引入新依赖。库文件放 data/decisions.db, 不进 git 也行。
"""
import os
import sqlite3
import threading
import time
import json

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("DECISIONS_DB", os.path.join(_BASE, "data", "decisions.db"))
_lock = threading.Lock()


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    """建表。幂等, 服务启动时调一次。"""
    with _lock:
        with _conn() as c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS decisions (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts          REAL NOT NULL,
                    source      TEXT NOT NULL,          -- text / file
                    input       TEXT NOT NULL,          -- 原文或文件名(截断)
                    category    TEXT,
                    destination TEXT,
                    hs_code     TEXT,
                    engine      TEXT,                   -- ai / rule
                    channels    TEXT,                   -- 推荐渠道id, JSON数组
                    total_usd   REAL,
                    elapsed_ms  INTEGER,
                    ok          INTEGER NOT NULL DEFAULT 1
                )
            """)
            c.execute("CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts)")


def summarize_input(payload: dict) -> str:
    """落库的输入摘要: 文本先脱敏、数字换标记, 只留前 120 字; 文件只记扩展名（文件名常带客户名）。"""
    if payload.get("summary"):
        return str(payload["summary"])[:120]
    if payload.get("file"):
        ext = os.path.splitext(str(payload["file"]))[1].lower()[:8]
        return f"文件导入（{ext or '未知格式'}）"
    try:
        from src.privacy import safe_fields
        return safe_fields.safe_text(str(payload.get("text") or ""), max_len=120).text
    except Exception:  # noqa: BLE001  脱敏失败宁可不存
        return "（输入未保存）"


def record_agent(card: dict, summary: str, elapsed_ms: int, source: str = "text") -> int | None:
    """agent 运行落库: 只存脱敏摘要和结构化结果。"""
    try:
        d = card.get("decision") or {}
        sh = card.get("shipment") or {}
        with _lock:
            with _conn() as c:
                cur = c.execute(
                    """INSERT INTO decisions
                       (ts, source, input, category, destination, hs_code, engine,
                        channels, total_usd, elapsed_ms, ok)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (time.time(), source, str(summary or "")[:120], str(sh.get("category") or ""),
                     str(sh.get("destination") or ""), str((card.get("customs") or {}).get("hs_code") or ""),
                     "ai" if card.get("engine") == "llm" else "rule",
                     json.dumps([(d.get("channel") or {}).get("name", "")], ensure_ascii=False),
                     float((card.get("cost") or {}).get("total_usd") or 0), int(elapsed_ms),
                     0 if card.get("failed") else 1),
                )
                return cur.lastrowid
    except Exception:
        return None


def record(payload: dict, card: dict | None, elapsed_ms: int,
           source: str = "text", ok: bool = True) -> int | None:
    """落一条决策。card 为 None 时只记失败。任何异常都吞掉——落库不能拖垮主流程。"""
    try:
        p = card.get("货物画像", {}) if card else {}
        d = card.get("决策卡", {}) if card else {}
        cost = d.get("③到岸成本穿透", {}) or {}
        customs = d.get("②报关预检", {}) or {}
        chans = d.get("①渠道选型", []) or []
        inp = summarize_input(payload)

        # engine 从报关归类方式推断: LLM 参与的会标注来源
        classify_by = str(customs.get("classify_by") or "")
        engine = "ai" if ("llm" in classify_by.lower() or "模型" in classify_by) else "rule"

        with _lock:
            with _conn() as c:
                cur = c.execute(
                    """INSERT INTO decisions
                       (ts, source, input, category, destination, hs_code, engine,
                        channels, total_usd, elapsed_ms, ok)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        time.time(), source, inp,
                        str(p.get("category") or ""), str(p.get("destination") or ""),
                        str(customs.get("hs_code") or ""), engine,
                        json.dumps([x.get("id") for x in chans if isinstance(x, dict)],
                                   ensure_ascii=False),
                        float(cost.get("total_usd") or 0), int(elapsed_ms), 1 if ok else 0,
                    ),
                )
                return cur.lastrowid
    except Exception:
        return None


def stats() -> dict:
    """给运行看板用：总量、成功率、AI/规则占比、平均耗时、最近10条。"""
    try:
        with _lock:
            with _conn() as c:
                total = c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
                ok = c.execute("SELECT COUNT(*) FROM decisions WHERE ok=1").fetchone()[0]
                rows = c.execute(
                    """SELECT engine, COUNT(*), AVG(elapsed_ms)
                       FROM decisions WHERE ok=1 GROUP BY engine"""
                ).fetchall()
                by_engine = {
                    (r[0] or "rule"): {"count": r[1], "avg_ms": round(r[2] or 0)}
                    for r in rows
                }
                recent = c.execute(
                    """SELECT ts, source, input, category, destination, hs_code,
                              engine, total_usd, elapsed_ms
                       FROM decisions ORDER BY ts DESC, id DESC LIMIT 10"""
                ).fetchall()
        return {
            "total": total,
            "ok": ok,
            "failed": total - ok,
            "by_engine": by_engine,
            "recent": [
                {
                    "time": time.strftime("%H:%M:%S", time.localtime(r[0])),
                    "source": r[1], "input": r[2][:80],
                    "category": r[3], "destination": r[4],
                    "hs_code": r[5], "engine": r[6],
                    "total_usd": r[7], "elapsed_ms": r[8],
                }
                for r in recent
            ],
        }
    except Exception:
        return {"total": 0, "ok": 0, "failed": 0, "by_engine": {}, "recent": []}


def migrate(old_path: str) -> int:
    """把旧版决策库（原文、文件名明文）迁到当前库, 迁移时脱敏: 文本换成脱敏摘要, 文件名只留扩展名。
    可重复执行: 同一时间戳 + 来源的记录不会重复写入。返回新写入的条数。"""
    init_db()
    src = sqlite3.connect(old_path, timeout=10)
    try:
        rows = src.execute(
            """SELECT ts, source, input, category, destination, hs_code, engine, channels,
                      total_usd, elapsed_ms, ok FROM decisions ORDER BY id""").fetchall()
    finally:
        src.close()
    n = 0
    with _lock:
        with _conn() as c:
            have = {(r[0], r[1]) for r in c.execute("SELECT ts, source FROM decisions").fetchall()}
            for r in rows:
                if (r[0], r[1]) in have:
                    continue
                payload = {"file": r[2]} if r[1] == "file" else {"text": r[2]}
                c.execute(
                    """INSERT INTO decisions (ts, source, input, category, destination, hs_code, engine,
                       channels, total_usd, elapsed_ms, ok) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (r[0], r[1], summarize_input(payload), *r[3:]))
                n += 1
    return n


if __name__ == "__main__":
    import sys as _sys
    if len(_sys.argv) == 3 and _sys.argv[1] == "--migrate":
        print(f"迁移 {migrate(_sys.argv[2])} 条到 {DB_PATH}（已脱敏）")
    else:
        init_db()
        print("DB:", DB_PATH)
        print(stats())
