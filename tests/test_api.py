"""
API 层自动化测试：直接从 HTTP 接口打, 不碰内部函数。

覆盖：
  - 页面 / 健康检查 / 配置
  - 账号密码登录 / token 门 / 限流 / 超长输入
  - 决策落库 + 运行看板
  - 文件上传 (csv/xlsx/txt/png)

跑法: D:/dev-tools/PYTHON/python.exe tests/test_api.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 用临时 db, 不污染真实决策库
_tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmpdb.close()
os.environ["DECISIONS_DB"] = _tmpdb.name
os.environ["DEMO_IP_LIMIT"] = "30"
os.environ["LLM_DAILY_LIMIT"] = "2"

from fastapi.testclient import TestClient

# main.py 的 else 分支才建 app —— import 时会走 else (因为不是 __main__)
from src.main import app
from src import store, guard

client = TestClient(app)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


print("[1] 基础接口")
r = client.get("/")
check("首页 200", r.status_code == 200 and "履约罗盘" in r.text)
r = client.get("/api/health")
check("健康检查 200 且带决策计数", r.status_code == 200 and "decisions" in r.json())
r = client.get("/api/config")
check("配置接口返回引擎状态", r.status_code == 200 and "engine" in r.json())
check("配置接口告知要登录", r.json().get("need_login") is True)

print("[2] 拼图 + 账号密码登录")
def solve():
    """测试里直接读服务端存的缺口坐标, 模拟人拖对了。"""
    cap = client.get("/api/captcha").json()
    x = guard._captchas[cap["id"]]["x"]
    r = client.post("/api/captcha/verify", json={"id": cap["id"], "x": x})
    return r.json()["voucher"]

r = client.post("/api/decide", json={"text": "100件口红 发德国"})
check("无 token 401", r.status_code == 401, str(r.status_code))
r = client.post("/api/decide", json={"text": "100件口红 发德国"},
                headers={"X-Session": "fake.token.here"})
check("假 token 401", r.status_code == 401, str(r.status_code))
cap = client.get("/api/captcha").json()
check("出题带图和块", all(k in cap for k in ("id", "bg", "piece", "y")))
check("缺口坐标不回前端", "x" not in cap)
r = client.post("/api/login", json={"username": "admin", "password": "你的使用密码123"})
check("没解拼图登录 401", r.status_code == 401, str(r.status_code))
r = client.post("/api/captcha/verify", json={"id": cap["id"], "x": 0})
check("拼图拖错 400", r.status_code == 400, str(r.status_code))
v = solve()
r = client.post("/api/login", json={"username": "root", "password": "你的使用密码123",
                                    "captcha_token": v})
check("错账号 401", r.status_code == 401, str(r.status_code))
v = solve()
r = client.post("/api/login", json={"username": "admin", "password": "wrong",
                                    "captcha_token": v})
check("错密码 401", r.status_code == 401, str(r.status_code))
v = solve()
r = client.post("/api/login", json={"username": "admin", "password": "你的使用密码123",
                                    "captcha_token": v})
check("正确账号密码 200", r.status_code == 200, str(r.status_code))
TOKEN = r.json().get("token", "") if r.status_code == 200 else ""
r = client.post("/api/login", json={"username": "admin", "password": "你的使用密码123",
                                    "captcha_token": v})
check("凭证一次性 401", r.status_code == 401, str(r.status_code))
check("登录返回 token", bool(TOKEN) and len(TOKEN) > 20)
PASS = {"X-Session": TOKEN}
r = client.get("/api/stats", headers=PASS)
check("看板也要登录", r.status_code == 200, str(r.status_code))

print("[3] 决策接口 + 落库")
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

print("[4] 看板数据")
s = client.get("/api/stats", headers=PASS).json()
check("看板有成功率字段", "ok" in s and "failed" in s)
check("看板有引擎占比", "by_engine" in s and isinstance(s["by_engine"], dict))
check("看板有最近记录", isinstance(s.get("recent"), list) and len(s["recent"]) >= 1)
check("看板带用量", "usage" in s and "llm_used" in s["usage"])
check("记录含耗时_ms", s["recent"][0].get("elapsed_ms", -1) >= 0)

print("[5] 文件上传")
csv_path = os.path.join(ROOT, "data", "test_invoice.csv")
if os.path.exists(csv_path):
    with open(csv_path, "rb") as f:
        r = client.post("/api/decide-file", headers=PASS,
                        files={"f": ("报关单.csv", f, "text/csv")})
    check("CSV 上传出卡", r.status_code == 200 and "决策卡" in r.json(),
          str(r.status_code))
    s2 = client.get("/api/stats", headers=PASS).json()
    check("文件决策也落库", s2["total"] == after + 1,
          f"{after}->{s2['total']}")
else:
    check("CSV 测试样本存在", False, "找不到 test_invoice.csv")

print("[6] 限流")
# 登录也占额度, 前面已用若干次, 连打 40 次必然触发
codes = []
for i in range(40):
    r = client.post("/api/decide", headers=PASS,
                    json={"text": f"100件测试货 value=1000 dest=美国 #{i}"})
    codes.append(r.status_code)
check("连打触发 429", 429 in codes, f"状态码集合={set(codes)}")

print()
print(f"通过 {passed} / 失败 {failed}")
try:
    os.unlink(_tmpdb.name)
except Exception:
    pass
if failed:
    sys.exit(1)
print("API 层全绿")
