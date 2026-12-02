"""
启动配置与机密校验。

企业级基线：
  - 生产环境必须显式给 ADMIN_PASSWORD_HASH 和 SESSION_SECRET, 缺一个就拒绝启动
  - 密码只认哈希, 不收明文；内置演示哈希仅在 APP_ENV=demo 下生效
  - 会话密钥长度 >= 32 字符
  - 所有限额集中在这里, 不在业务代码里散落默认值

生成密码哈希：
  python -m src.config --hash "你的密码"

环境变量：
  APP_ENV=demo|production   默认 demo
  ADMIN_USER                默认 admin
  ADMIN_PASSWORD_HASH       pbkdf2_sha256$轮数$salt$digest
  SESSION_SECRET            至少 32 字符
  SESSION_IDLE_MIN          闲置多少分钟失效, 默认 30
  SESSION_MAX_HOURS         绝对有效期小时, 默认 8
  DEMO_IP_LIMIT             每分钟请求上限, 默认 8
  LLM_DAILY_LIMIT           每日 LLM 调用上限, 默认 400（一次 agent 运行最多 12 次）
  AGENT_DAILY_RUNS_PER_IP   每个 IP 每天最多跑几次 agent, 默认 60
  LOGIN_MAX_FAIL            连续失败几次锁定, 默认 5
  LOGIN_LOCK_MIN            锁定时长分钟, 默认 15
  ADMIN_MAX_SESSIONS        admin 同时在线的会话数, 默认 3
  USERS_JSON                其他账号, JSON 数组, 每项:
                            {"user": "judge", "role": "internal|customer", "tier": "standard|vip",
                             "hash": "pbkdf2_sha256$...", "max_sessions": 30}
                            role=internal 能看底价、返点、毛利和规则内部备注; customer 只看报价与公开说明。
                            max_sessions 是同一账号允许同时在线的会话数（多位评委共用一个测试账号时调大）。
"""
import json
import hashlib
import hmac
import os
import secrets
import sys

DEFAULT_ROUNDS = 240000
_MIN_SECRET_LEN = 32

# 仅 demo 模式使用的内置演示密码哈希。生产模式不会被加载。
_DEMO_SALT = "fc-demo-2026"
_DEMO_HASH = "6101701a892b1831e6aa266f516191fb8372b21f9de813ff364b7f1691ecca5b"
_DEMO_ROUNDS = 120000


_DOLLAR_HINT = ("如果是用 Docker Compose 的 .env 传进来的: 哈希里的 $ 会被当成变量展开截断, "
                "在 .env 里把整个值用单引号包起来（例如 ADMIN_PASSWORD_HASH='pbkdf2_sha256$...'）。")


def _hash_shape_ok(h: str) -> bool:
    """pbkdf2_sha256$轮数$32位十六进制盐$64位十六进制摘要。"""
    parts = (h or "").split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256" or not parts[1].isdigit():
        return False
    hexd = set("0123456789abcdef")
    return all(p and set(p.lower()) <= hexd for p in parts[2:])


class ConfigError(RuntimeError):
    """配置不合规。启动时直接抛, 不带着隐患继续跑。"""


def hash_password(password: str, rounds: int = DEFAULT_ROUNDS) -> str:
    """生成可存进环境变量的密码哈希。"""
    if not password or len(password) < 8:
        raise ConfigError("密码至少 8 个字符")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt), rounds).hex()
    return f"pbkdf2_sha256${rounds}${salt}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    """恒定时间校验。格式坏了直接 False, 不抛。"""
    try:
        alg, rounds, salt, digest = (encoded or "").split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                                  bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(got, digest)
    except Exception:
        return False


def demo_hash() -> str:
    """给测试/路演用的内置哈希。"""
    return f"pbkdf2_sha256${_DEMO_ROUNDS}${_DEMO_SALT.encode().hex()}${_DEMO_HASH}"


# 评委演示入口用的虚拟账号名（DEMO_OPEN=1 时才注册）。只发客户视角，内部接口进不去。
DEMO_USER = "demo-visitor"


def _int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name, "")
    try:
        v = int(raw) if raw else default
    except ValueError:
        raise ConfigError(f"{name} 必须是整数, 拿到 {raw!r}")
    if v < minimum:
        raise ConfigError(f"{name} 至少 {minimum}, 拿到 {v}")
    return v


class Config:
    def __init__(self):
        self.env = os.environ.get("APP_ENV", "demo").strip().lower() or "demo"
        self.production = self.env in ("prod", "production")

        self.admin_user = os.environ.get("ADMIN_USER", "admin").strip() or "admin"
        encoded = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()
        if encoded and not _hash_shape_ok(encoded):
            raise ConfigError("ADMIN_PASSWORD_HASH 格式不对。" + _DOLLAR_HINT)
        if not encoded:
            if self.production:
                raise ConfigError(
                    "生产环境必须设置 ADMIN_PASSWORD_HASH。"
                    "用 python -m src.config --hash '你的密码' 生成。"
                )
            encoded = demo_hash()
        self.password_hash = encoded

        secret = os.environ.get("SESSION_SECRET", "").strip()
        if self.production and len(secret) < _MIN_SECRET_LEN:
            raise ConfigError(
                f"生产环境 SESSION_SECRET 至少 {_MIN_SECRET_LEN} 字符, 当前 {len(secret)}"
            )
        self.session_secret = secret or secrets.token_hex(32)

        self.users = self._load_users()

        self.session_idle_min = _int("SESSION_IDLE_MIN", 30)
        self.session_max_hours = _int("SESSION_MAX_HOURS", 8)
        self.ip_limit = _int("DEMO_IP_LIMIT", 8)
        self.llm_limit = _int("LLM_DAILY_LIMIT", 400)
        self.agent_runs_per_ip = _int("AGENT_DAILY_RUNS_PER_IP", 60)
        self.login_max_fail = _int("LOGIN_MAX_FAIL", 5)
        self.login_lock_min = _int("LOGIN_LOCK_MIN", 15)
        self.captcha_ttl = _int("CAPTCHA_TTL", 90)
        self.captcha_ip_limit = _int("CAPTCHA_IP_LIMIT", 20)
        # 前面有自己配的反向代理（nginx 会覆盖写 X-Real-IP）时才打开; 否则客户端能伪造 IP 绕过限流
        self.trust_proxy = os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes")
        # 评委演示入口: 开了以后 /api/demo-login 能直接发一个只读的客户视角会话,
        # 评委点开链接就能用, 不用找账号、不用拖拼图。只发 customer 角色, 内部接口依旧进不去。
        # 比赛窗口开着, 结束后关掉即可（关掉后 demo-login 直接 403）。
        self.demo_open = os.environ.get("DEMO_OPEN", "").strip().lower() in ("1", "true", "yes")
        if self.demo_open:
            # 账号表里必须有这一条, 否则会话校验会把它当成"账号被删"直接吊销。
            # 用内置演示哈希: 权限和演示入口本身一样（客户视角）, 多开一个登录口不引入新权限。
            self.users.setdefault(DEMO_USER, {"role": "customer", "tier": "demo",
                                              "hash": demo_hash(), "max_sessions": 200})

    def _load_users(self) -> dict:
        users = {self.admin_user: {"role": "internal", "tier": "standard", "hash": self.password_hash,
                                   "max_sessions": _int("ADMIN_MAX_SESSIONS", 3)}}
        raw = os.environ.get("USERS_JSON", "").strip()
        if not raw:
            return users
        try:
            rows = json.loads(raw)
        except json.JSONDecodeError:
            raise ConfigError("USERS_JSON 不是合法 JSON")
        if not isinstance(rows, list):
            raise ConfigError("USERS_JSON 必须是数组")
        for row in rows:
            if not isinstance(row, dict):
                raise ConfigError("USERS_JSON 每一项必须是对象")
            name = str(row.get("user", "")).strip()
            role = row.get("role", "customer")
            h = str(row.get("hash", ""))
            if not name or name in users:
                raise ConfigError(f"USERS_JSON 账号名为空或重复: {name!r}")
            if role not in ("internal", "customer"):
                raise ConfigError(f"USERS_JSON 账号 {name} 的 role 只能是 internal 或 customer")
            if not _hash_shape_ok(h):
                raise ConfigError(f"USERS_JSON 账号 {name} 的 hash 格式不对, 用 python -m src.config --hash 生成。"
                                  + _DOLLAR_HINT)
            try:
                ms = int(row.get("max_sessions", 1))
            except (TypeError, ValueError):
                raise ConfigError(f"USERS_JSON 账号 {name} 的 max_sessions 必须是整数")
            if not 1 <= ms <= 200:
                raise ConfigError(f"USERS_JSON 账号 {name} 的 max_sessions 要在 1 到 200 之间")
            users[name] = {"role": role, "tier": str(row.get("tier", "standard")), "hash": h, "max_sessions": ms}
        return users

    def public(self) -> dict:
        """可以写进日志/接口的配置, 不含任何机密。"""
        return {
            "env": self.env,
            "admin_user": self.admin_user,
            "session_idle_min": self.session_idle_min,
            "session_max_hours": self.session_max_hours,
            "ip_limit": self.ip_limit,
            "llm_limit": self.llm_limit,
            "users": {u: {"role": v["role"], "tier": v["tier"], "max_sessions": v["max_sessions"]}
                      for u, v in self.users.items()},
            "login_max_fail": self.login_max_fail,
            "login_lock_min": self.login_lock_min,
            "captcha_ttl": self.captcha_ttl,
            "demo_open": self.demo_open,
        }


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--hash":
        print(hash_password(sys.argv[2]))
    else:
        import json
        print(json.dumps(Config().public(), ensure_ascii=False, indent=2))
