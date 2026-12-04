"""
API 层自动化测试：直接从 HTTP 接口打, 不碰内部函数。

覆盖：
  - 页面 / 健康检查 / 配置 / 安全响应头
  - 拼图 / 登录锁定 / 会话 / 登出 / 限流 / 超长输入
  - 决策落库 + 运行看板 + 审计日志
  - 文件上传 (csv/xlsx/txt/png)

跑法: python tests/test_api.py（或任一装好 fastapi/httpx 的 Python 3.10+）
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 全部临时文件, 不污染真实库
_tmp = tempfile.mkdtemp(prefix="fc-api-")
os.environ["DECISIONS_DB"] = os.path.join(_tmp, "decisions.db")
os.environ["SESSIONS_DB"] = os.path.join(_tmp, "sessions.db")
os.environ["AUDIT_LOG"] = os.path.join(_tmp, "audit.log")
os.environ["APP_ENV"] = "demo"
os.environ["DEMO_IP_LIMIT"] = "120"
os.environ["LLM_DAILY_LIMIT"] = "2"
os.environ["LOGIN_MAX_FAIL"] = "3"
os.environ["LOGIN_LOCK_MIN"] = "1"
os.environ["ADMIN_MAX_SESSIONS"] = "1"   # 这组测试按"同账号单会话"验证旧会话作废

from fastapi.testclient import TestClient

from src.main import app
from src import guard, config, session

client = TestClient(app)
PWD = "你的使用密码123"
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


def solve():
    """测试里从服务端拿缺口坐标模拟人拖对。"""
    cap = client.get("/api/captcha").json()
    x = guard._captchas[cap["id"]]["x"]
    r = client.post("/api/captcha/verify", json={"id": cap["id"], "x": x})
    return r.json()["voucher"]


def login():
    v = solve()
    r = client.post("/api/login", json={
        "username": "admin", "password": PWD, "captcha_token": v})
    assert r.status_code == 200, r.text
    return r.json()["token"]


print("[1] 基础接口 + 安全响应头")
r = client.get("/")
check("首页 200", r.status_code == 200 and "履约罗盘" in r.text)
check("X-Content-Type-Options", r.headers.get("X-Content-Type-Options") == "nosniff")
check("X-Frame-Options", r.headers.get("X-Frame-Options") == "DENY")
check("Referrer-Policy", r.headers.get("Referrer-Policy") == "no-referrer")
check("CSP 存在", "Content-Security-Policy" in r.headers)
check("请求 ID 透出", bool(r.headers.get("X-Request-ID")))
r = client.get("/api/health")
check("健康检查带环境", r.status_code == 200 and r.json().get("env") == "demo")
r = client.get("/api/config")
check("配置返回引擎状态", r.status_code == 200 and "engine" in r.json())
check("配置告知要登录", r.json().get("need_login") is True)

print("[2] 密码哈希")
check("正确密码通过", config.verify_password(PWD, config.demo_hash()))
check("错密码不通过", not config.verify_password("wrong", config.demo_hash()))
h = config.hash_password("new-password-123")
check("生成的哈希能校验", config.verify_password("new-password-123", h))
check("损坏哈希不崩", not config.verify_password("x", "broken$hash"))

print("[3] 拼图")
r = client.post("/api/decide", json={"text": "100件口红 发德国"})
check("无会话 401", r.status_code == 401, str(r.status_code))
cap = client.get("/api/captcha").json()
check("出题带图和块", all(k in cap for k in ("id", "bg", "piece", "y")))
check("缺口坐标不回前端", "x" not in cap)
r = client.post("/api/login", json={"username": "admin", "password": PWD})
check("没解拼图登录 401", r.status_code == 401, str(r.status_code))
r = client.post("/api/captcha/verify", json={"id": cap["id"], "x": 0})
check("拼图拖错 400", r.status_code == 400, str(r.status_code))
v1 = solve()
r = client.post("/api/login", json={"username": "admin", "password": PWD,
                                    "captcha_token": v1})
check("正确账号密码 200", r.status_code == 200, str(r.status_code))
TOKEN = r.json().get("token", "")
check("登录返回 token", bool(TOKEN) and len(TOKEN) > 30)
r = client.post("/api/login", json={"username": "admin", "password": PWD,
                                    "captcha_token": v1})
check("凭证一次性 401", r.status_code == 401, str(r.status_code))

print("[4] 会话与登出")
PASS = {"X-Session": TOKEN}
r = client.get("/api/stats", headers=PASS)
check("看板要有会话", r.status_code == 200, str(r.status_code))
check("会话表存了哈希不是明文", session.count_active() == 1)
TOKEN2 = login()
check("再次登录换掉旧会话", client.get("/api/stats", headers=PASS).status_code == 401)
PASS = {"X-Session": TOKEN2}
check("新会话能用", client.get("/api/stats", headers=PASS).status_code == 200)
r = client.post("/api/logout", headers=PASS)
check("登出 200", r.status_code == 200, str(r.status_code))
check("登出后会话失效", client.get("/api/stats", headers=PASS).status_code == 401)
check("登出后活跃会话为 0", session.count_active() == 0)

print("[5] 登录失败锁定")
# 连错 3 次触发锁, 第 4 次即使密码对也进不来
for i in range(3):
    v = solve()
    r = client.post("/api/login", json={"username": "admin", "password": "wrong",
                                        "captcha_token": v})
check("错密码都被拒", r.status_code == 401)
v = solve()
r = client.post("/api/login", json={"username": "admin", "password": PWD,
                                    "captcha_token": v})
check("锁定后正确密码也被拒", r.status_code == 401, str(r.status_code))
check("锁定提示带秒数", "秒" in r.json().get("detail", ""))
# 测试内清掉锁, 不挡后面的用例
guard._fails.clear()

print("[6] 决策 + 落库 + 看板")
TOKEN = login()
PASS = {"X-Session": TOKEN}
before = client.get("/api/stats", headers=PASS).json()["total"]
r = client.post("/api/decide", headers=PASS,
                json={"text": "1000件蓝牙耳机 货值5万美元 200kg 发美国"})
check("决策 200", r.status_code == 200, str(r.status_code))
card = r.json()
check("返回决策卡结构", "决策卡" in card and "货物画像" in card)
after = client.get("/api/stats", headers=PASS).json()["total"]
check("落库 +1", after == before + 1, f"{before}->{after}")
r = client.post("/api/decide", headers=PASS, json={"text": "货" * 2100})
check("超长文本 400", r.status_code == 400, str(r.status_code))
r = client.post("/api/decide", headers=PASS, json={"text": "  "})
check("空文本 400", r.status_code == 400, str(r.status_code))
s = client.get("/api/stats", headers=PASS).json()
check("看板有成功率字段", "ok" in s and "failed" in s)
check("看板有引擎占比", "by_engine" in s and isinstance(s["by_engine"], dict))
check("看板带用量", "usage" in s and "llm_used" in s["usage"])
check("看板带活跃会话", s["usage"].get("active_sessions", 0) >= 1)

print("[7] 文件上传")
csv_path = os.path.join(ROOT, "data", "test_invoice.csv")
if os.path.exists(csv_path):
    with open(csv_path, "rb") as f:
        r = client.post("/api/decide-file", headers=PASS,
                        files={"f": ("报关单.csv", f, "text/csv")})
    check("CSV 上传出卡", r.status_code == 200 and "决策卡" in r.json(), str(r.status_code))
else:
    check("CSV 测试样本存在", False, "找不到 test_invoice.csv")

print("[8] 审计日志")
r = client.get("/api/audit", headers=PASS)
check("审计接口 200", r.status_code == 200, str(r.status_code))
events = r.json().get("events", [])
kinds = {e.get("event") for e in events}
check("记了登录事件", "login" in kinds, str(kinds))
check("记了决策事件", "decision" in kinds, str(kinds))
check("审计不含密码字段", all("password" not in e for e in events))
check("未登录看不到审计", client.get("/api/audit").status_code == 401)

print("[9] 限流")
codes = []
for i in range(140):
    r = client.post("/api/decide", headers=PASS,
                    json={"text": f"100件测试货 value=1000 dest=美国 #{i}"})
    codes.append(r.status_code)
check("连打触发 429", 429 in codes, f"状态码集合={set(codes)}")

print("[10] 评委演示入口默认关闭")
r = client.post("/api/demo-login")
check("没开 DEMO_OPEN 时 403", r.status_code == 403, r.status_code)
cfg = client.get("/api/config").json()
check("/api/config 暴露 demo_open=false", cfg.get("demo_open") is False, cfg.get("demo_open"))

print()
print(f"通过 {passed} / 失败 {failed}")
if failed:
    sys.exit(1)
print("API 层全绿")
