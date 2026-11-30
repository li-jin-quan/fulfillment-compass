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
  LLM_DAILY_LIMIT           每日 LLM 调用上限, 默认 60
  LOGIN_MAX_FAIL            连续失败几次锁定, 默认 5
  LOGIN_LOCK_MIN            锁定时长分钟, 默认 15
"""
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

        self.session_idle_min = _int("SESSION_IDLE_MIN", 30)
        self.session_max_hours = _int("SESSION_MAX_HOURS", 8)
        self.ip_limit = _int("DEMO_IP_LIMIT", 8)
        self.llm_limit = _int("LLM_DAILY_LIMIT", 60)
        self.login_max_fail = _int("LOGIN_MAX_FAIL", 5)
        self.login_lock_min = _int("LOGIN_LOCK_MIN", 15)
        self.captcha_ttl = _int("CAPTCHA_TTL", 90)
        self.captcha_ip_limit = _int("CAPTCHA_IP_LIMIT", 20)

    def public(self) -> dict:
        """可以写进日志/接口的配置, 不含任何机密。"""
        return {
            "env": self.env,
            "admin_user": self.admin_user,
            "session_idle_min": self.session_idle_min,
            "session_max_hours": self.session_max_hours,
            "ip_limit": self.ip_limit,
            "llm_limit": self.llm_limit,
            "login_max_fail": self.login_max_fail,
            "login_lock_min": self.login_lock_min,
            "captcha_ttl": self.captcha_ttl,
        }


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--hash":
        print(hash_password(sys.argv[2]))
    else:
        import json
        print(json.dumps(Config().public(), ensure_ascii=False, indent=2))
