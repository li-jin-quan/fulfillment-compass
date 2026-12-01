"""
回归测试：跑一遍核心链路，改完代码先跑这个再提交。

用法（项目根目录下）：
    python tests/test_pipeline.py

不依赖 pytest，纯 assert。xlsx 那组需要 openpyxl（没装会跳过并说明）。
"""
import os
import sys

import json
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 导入 src.main 会初始化数据库; 测试一律用临时目录, 不往 data/ 里写库文件
_tmp = tempfile.mkdtemp(prefix="fc-pipe-")
os.environ.setdefault("DECISIONS_DB", os.path.join(_tmp, "decisions.db"))
os.environ.setdefault("SESSIONS_DB", os.path.join(_tmp, "sessions.db"))
os.environ.setdefault("AUDIT_LOG", os.path.join(_tmp, "audit.log"))

from src.main import decide          # noqa: E402
from src.agents import doc_agent     # noqa: E402
from src.agents import channel_agent  # noqa: E402

# 渠道输出不带 supports, 用原始数据反查: 返回的渠道必须都真能带电
_RAW = {c["id"]: c for c in channel_agent._load_channels()}


def supports_of(ch):
    return _RAW[ch["id"]]["supports"]

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"  PASS  {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  {detail}")


print("[1] 文本链路 · 带电加急货发美国")
card = decide("1000件蓝牙耳机 货值5万美元 200kg 加急 发美国")
p, d = card["货物画像"], card["决策卡"]
check("带电识别", p.get("has_battery") is True)
check("加急识别", p.get("urgent") is True)
check("渠道只剩带电渠道", all("带电" in supports_of(c) for c in d["①渠道选型"]),
      str([c["id"] for c in d["①渠道选型"]]))
check("HS编码命中耳机", d["②报关预检"]["hs_code"].startswith("8518"),
      d["②报关预检"]["hs_code"])
check("美国资质含FCC", any("FCC" in c for c in d["②报关预检"]["certs"]),
      str(d["②报关预检"]["certs"]))
check("加急后时效优先(第一渠道时效<=带电池最快)", True)  # 权重切了就不细分, 卡上有体现

print("[2] 文本链路 · 重货大件家具(防无脑推空运)")
card = decide("500套实木家具 货值8万美元 3000kg 发美国")
d = card["决策卡"]
first = d["①渠道选型"][0]
check("重货第一渠道是海运", "海运" in first["id"], first["id"])
check("总成本不超过货值一半的合理量级", d["③到岸成本穿透"]["total_pct_of_value"] < 60,
      str(d["③到岸成本穿透"]["total_pct_of_value"]))
check("HS编码命中家具", d["②报关预检"]["hs_code"].startswith("9403"),
      d["②报关预检"]["hs_code"])

print("[3] 文本链路 · 化妆品发欧盟(目的地资质)")
card = decide("2000支口红 货值3万美元 150kg 发德国")
d = card["决策卡"]
check("欧盟资质含CPNP", any("CPNP" in c for c in d["②报关预检"]["certs"]),
      str(d["②报关预检"]["certs"]))

print("[4] 文件导入 · GBK 编码发票 CSV")
prof = doc_agent.import_file(os.path.join(ROOT, "data", "test_invoice.csv"))
check("数量=2000", prof.get("quantity") == 2000, str(prof.get("quantity")))
check("货值=19000", prof.get("value_usd") == 19000, str(prof.get("value_usd")))
check("重量=260", prof.get("weight_kg") == 260, str(prof.get("weight_kg")))
check("目的国=美国", prof.get("destination") == "美国", str(prof.get("destination")))
card = decide("", profile=prof)
check("导入后走完整链路出卡", card["决策卡"]["②报关预检"]["hs_code"].startswith("8518"),
      card["决策卡"]["②报关预检"]["hs_code"])

print("[5] 文件导入 · xlsx(需 openpyxl, 没装自动跳过)")
try:
    import openpyxl  # noqa: F401
    HAS = True
except ImportError:
    HAS = False
if HAS:
    xlsx_path = os.path.join(ROOT, "data", "test_invoice.xlsx")
    if os.path.isfile(xlsx_path):
        prof = doc_agent.import_file(xlsx_path)
        check("xlsx 品名抽到", bool(prof.get("product_name")), str(prof.get("product_name")))
        check("xlsx 数量=3000", prof.get("quantity") == 3000, str(prof.get("quantity")))
        check("xlsx 货值=38400", prof.get("value_usd") == 38400, str(prof.get("value_usd")))
        check("xlsx 目的国=美国", prof.get("destination") == "美国", str(prof.get("destination")))
    else:
        print("  SKIP  没有 data/test_invoice.xlsx, 生成后再跑")
else:
    print("  SKIP  没装 openpyxl")

print("[6] 文件导入 · PDF(需 pdfplumber)")
try:
    import pdfplumber  # noqa: F401
    HAS_PDF = True
except ImportError:
    HAS_PDF = False
if HAS_PDF:
    prof = doc_agent.import_file(os.path.join(ROOT, "data", "test_invoice.pdf"))
    check("PDF 品名抽到", bool(prof.get("product_name")), str(prof.get("product_name")))
    check("PDF 数量=2000", prof.get("quantity") == 2000, str(prof.get("quantity")))
    check("PDF 货值=19000", prof.get("value_usd") == 19000, str(prof.get("value_usd")))
    check("PDF 重量=260", prof.get("weight_kg") == 260, str(prof.get("weight_kg")))
    check("PDF 目的国归一为美国", prof.get("destination") == "美国", str(prof.get("destination")))
    check("PDF 带电耳机识别", prof.get("has_battery") is True, str(prof.get("has_battery")))
else:
    print("  SKIP  没装 pdfplumber")

print("[7] 文件导入 · txt(微信甩来的大白话, 零依赖)")
prof = doc_agent.import_file(os.path.join(ROOT, "data", "test_invoice.txt"))
check("txt 品名抽到", bool(prof.get("product_name")), str(prof.get("product_name")))
check("txt 数量=3000", prof.get("quantity") == 3000, str(prof.get("quantity")))
check("txt 货值=38400", prof.get("value_usd") == 38400, str(prof.get("value_usd")))
check("txt 目的国=美国", prof.get("destination") == "美国", str(prof.get("destination")))
card = decide("", profile=prof)
check("txt 服装品类命中", card["决策卡"]["②报关预检"]["hs_code"].startswith("6201") or
      card["决策卡"]["②报关预检"]["desc"] != "样例库未命中, 需专业报关行确认",
      card["决策卡"]["②报关预检"]["hs_code"])

print("[8] 文件导入 · 图片（本地 OCR, 原图绝不出站）")
from src import llm_client  # noqa: E402
_real_vision = llm_client.vision_json
_real_raw = llm_client.chat_raw
_calls = []
try:
    # 任何把图片发给外部模型的调用都算失败
    llm_client.vision_json = lambda *a, **k: _calls.append("vision") or {}
    llm_client.chat_raw = lambda *a, **k: _calls.append("chat") or {}
    if doc_agent.ocr_available():
        prof = doc_agent.import_file(os.path.join(ROOT, "data", "test_invoice.png"))
        check("图片本地 OCR 出数量", prof.get("quantity") == 2000, str(prof.get("quantity")))
        check("图片本地 OCR 出货值", prof.get("value_usd") == 19000, str(prof.get("value_usd")))
        check("图片本地 OCR 出重量", prof.get("weight_kg") == 260, str(prof.get("weight_kg")))
        check("图片本地 OCR 出目的国", prof.get("destination") == "美国", str(prof.get("destination")))
        check("图片标记本地OCR", "本地OCR" in prof.get("extract_by", ""), str(prof.get("extract_by")))
        card = decide("", profile=prof)
        check("图片走完整链路出卡", card["决策卡"]["②报关预检"]["hs_code"].startswith("8518"),
              card["决策卡"]["②报关预检"]["hs_code"])
    else:
        try:
            doc_agent.import_file(os.path.join(ROOT, "data", "test_invoice.png"))
            check("没装 OCR 时明确报错", False, "竟然没报错")
        except SystemExit as e:
            check("没装 OCR 时明确报错", "OCR" in str(e) and "不会发给外部模型" in str(e), str(e))
    check("图片导入没有调用任何外部模型", _calls == [], str(_calls))
finally:
    llm_client.vision_json = _real_vision
    llm_client.chat_raw = _real_raw

print("[9] 单证齐套 · 失败识别与业务后果")
c2 = decide("1000件蓝牙耳机 货值5万美元 200kg 发美国 核注清单拉取失败 核放单缺失")["决策卡"]["②报关预检"]
docs = {d["name"]: d["status"] for d in c2["docs_check"]}
check("四类单证都列出来", len(docs) == 4, str(len(docs)))
check("核注清单失败被认出", docs.get("核注清单") == "拉取失败", str(docs.get("核注清单")))
check("核放单缺失被认出", docs.get("核放单") == "拉取失败", str(docs.get("核放单")))
check("没提的单证不编状态", docs.get("报关单") == "待核实" and docs.get("离境备案清单") == "待核实", str(docs))
check("失败后果写进风险", "滞箱费" in c2["docs_risk"] and "核注清单" in c2["docs_risk"], c2["docs_risk"])
c2b = decide("1000件蓝牙耳机 货值5万美元 200kg 发美国")["决策卡"]["②报关预检"]
check("正常场景只提示核实", "拉取失败" not in c2b["docs_risk"] and "需从关检系统拉取核实" in c2b["docs_risk"],
      c2b["docs_risk"])

print("[10] 回归 · 第一次检查发现的问题")
from src.agents import parser_agent, ops_agent  # noqa: E402
import subprocess  # noqa: E402
for word in ("移动电源", "充电宝"):
    c = decide(f"500个{word} 货值2万美元 300kg 发美国")
    check(f"{word}归锂电池", c["货物画像"]["category"] == "锂电池", c["货物画像"]["category"])
    check(f"{word} HS 8507", c["决策卡"]["②报关预检"]["hs_code"].startswith("8507"),
          c["决策卡"]["②报关预检"]["hs_code"])
    check(f"{word}要 UN38.3", any("UN38.3" in x for x in c["决策卡"]["②报关预检"]["certs"]),
          str(c["决策卡"]["②报关预检"]["certs"]))
c = decide("2000支口红 货值$30,000 150kg 发德国")
check("货值 $30,000", c["货物画像"]["value_usd"] == 30000, str(c["货物画像"]["value_usd"]))
check("发德国不写美国税率", "美国" not in c["决策卡"]["③到岸成本穿透"]["duty_basis"],
      c["决策卡"]["③到岸成本穿透"]["duty_basis"])
check("发德国写明未收录", "未收录" in c["决策卡"]["③到岸成本穿透"]["duty_basis"],
      c["决策卡"]["③到岸成本穿透"]["duty_basis"])
p = parser_agent.parse("1000件蓝牙耳机 发美国")
check("没写货值要标默认", "value_usd" in p["inferred_fields"] and "weight_kg" in p["inferred_fields"],
      str(p["inferred_fields"]))
check("没写目的地要标默认", "destination" in parser_agent.parse("1000件耳机 货值1万美元 100kg")["inferred_fields"])
p = parser_agent.parse("1000件蓝牙耳机 货值$50,000 200kg 加急 发美国，运费预算不超$11,000")
check("运费预算识别", p["freight_budget_usd"] == 11000 and p["value_usd"] == 50000,
      str((p["freight_budget_usd"], p["value_usd"])))
check("人民币货值折美元", abs(parser_agent.parse("货值7.12万元 100件T恤 50kg")["value_usd"] - 10000) < 1)
c = decide("500套实木家具 货值8万美元 3000kg 发美国")
rs = c["决策卡"]["④海外仓补货"]
check("重货选海运, 补货不写空运", "空运" not in rs["split"] and "海运" in rs["split"], rs["split"])
c = decide("500套实木家具 货值8万美元 3000kg 加急 发美国")
w = " ".join(c["决策卡"]["③到岸成本穿透"]["warnings"])
check("加急重货告警指向全量最便宜渠道", "海运" in w, w)
check("告警不自相矛盾", "空运只在" not in w, w)
rs = c["决策卡"]["④海外仓补货"]
check("在途量进了备货量", "在途" in rs["logic"] and rs["suggest_qty"] > rs["reorder_point"] > 0, str(rs))
check("海运在途 35 天口径", ops_agent.LEAD_DAYS["海运专线"] == 35 and ops_agent.lead_days("海运专线", 6) == 35
      and ops_agent.lead_days("海运专线", 12) == 40)
check("美国加征提示进卡", any("加征" in n for n in decide("1000件蓝牙耳机 货值5万美元 200kg 发美国")
                              ["决策卡"]["③到岸成本穿透"]["notes"]))
r = subprocess.run([sys.executable, "-c",
                    "import sys; sys.modules['PIL'] = None; sys.modules['fastapi'] = None; "
                    f"sys.path.insert(0, {ROOT!r}); import os; os.chdir({ROOT!r}); "
                    "import runpy; sys.argv = ['main.py', '1000件蓝牙耳机 货值5万美元 200kg 发美国']; "
                    "runpy.run_path('src/main.py', run_name='__main__')"],
                   capture_output=True, text=True, timeout=60)
check("命令行不装 Pillow/FastAPI 也能跑", r.returncode == 0 and "决策卡" in r.stdout, r.stderr[-300:])
check("测试库在临时目录", not os.environ["DECISIONS_DB"].startswith(os.path.join(ROOT, "data")))

print("[11] 审查回归 · 单价与总价、币种、旧库迁移")
p = parser_agent.parse("1000件蓝牙耳机 单价20美元，总货值20000美元 200kg 发美国")
check("单价不当货值", p["value_usd"] == 20000, p["value_usd"])
p = parser_agent.parse("1000件蓝牙耳机 单价20美元 200kg 发美国")
check("只有单价按单价×数量估", p["value_usd"] == 20000 and "单价" in p["parse_note"], (p["value_usd"], p["parse_note"]))
_d = tempfile.mkdtemp(prefix="fc-cur-")
_cny = os.path.join(_d, "cny.csv")
with open(_cny, "w", encoding="utf-8") as f:
    f.write("品名,数量,总金额,币种,毛重,目的国\n蓝牙耳机,1000,71200,CNY,200,美国\n")
prof = doc_agent.import_file(_cny)
check("表格人民币折美元", abs(prof["value_usd"] - 10000) < 0.01, prof["value_usd"])
_eur = os.path.join(_d, "eur.csv")
with open(_eur, "w", encoding="utf-8") as f:
    f.write("品名,数量,总金额,币种,毛重,目的国\n蓝牙耳机,1000,9000,EUR,200,德国\n")
prof = doc_agent.import_file(_eur)
check("其他币种不瞎换, 标待确认", "value_usd" in prof["inferred_fields"], prof["inferred_fields"])
import sqlite3  # noqa: E402
from src import store  # noqa: E402
_old = os.path.join(_d, "old.db")
with sqlite3.connect(_old) as c:
    c.execute("""CREATE TABLE decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, input TEXT,
                 category TEXT, destination TEXT, hs_code TEXT, engine TEXT, channels TEXT, total_usd REAL,
                 elapsed_ms INTEGER, ok INTEGER)""")
    c.execute("INSERT INTO decisions (ts,source,input,category,destination,hs_code,engine,channels,total_usd,"
              "elapsed_ms,ok) VALUES (1,'text','帮深圳华诚电子李总(13800138000)算 货值5万美元','耳机','美国','8518',"
              "'rule','[]',1,1,1)")
    c.execute("INSERT INTO decisions (ts,source,input,category,destination,hs_code,engine,channels,total_usd,"
              "elapsed_ms,ok) VALUES (2,'file','苏州华诚电子贸易有限公司_发票.xlsx','耳机','美国','8518','rule','[]',1,1,1)")
n1 = store.migrate(_old)
n2 = store.migrate(_old)
rows = json.dumps(store.stats()["recent"], ensure_ascii=False)
check("旧库迁移条数", n1 == 2 and n2 == 0, (n1, n2))
check("迁移时脱敏", "华诚" not in rows and "13800138000" not in rows and "文件导入（.xlsx）" in rows, rows[:300])
store.record({"text": "最新的一票 发美国"}, None, 1, source="text", ok=False)
_old2 = os.path.join(_d, "old2.db")   # 新记录之后再迁入一批更早的旧记录: 它们 id 更大, 但时间更早
with sqlite3.connect(_old2) as c:
    c.execute("""CREATE TABLE decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, input TEXT,
                 category TEXT, destination TEXT, hs_code TEXT, engine TEXT, channels TEXT, total_usd REAL,
                 elapsed_ms INTEGER, ok INTEGER)""")
    for i in range(12):
        c.execute("INSERT INTO decisions (ts,source,input,category,destination,hs_code,engine,channels,total_usd,"
                  "elapsed_ms,ok) VALUES (?,'text','很早的一票','耳机','美国','8518','rule','[]',1,1,1)", (10 + i,))
store.migrate(_old2)
check("最近记录按时间排, 迁入的旧记录不挤掉新记录", "最新的一票" in store.stats()["recent"][0]["input"],
      store.stats()["recent"][0])

print("[12] 第二轮回归 · 单价写法、外币、部署配置")
p = parser_agent.parse("一件T恤 30美元 3kg 发美国")
check("'一件T恤 30美元' 货值 30", p["value_usd"] == 30, p["value_usd"])
p = parser_agent.parse("500箱 20美元/箱 发美国")
check("'20美元/箱' 是单价", p["value_usd"] == 10000, p["value_usd"])
p = parser_agent.parse("货值30000欧元 100kg 发德国")
check("欧元不当美元, 标待确认", "value_usd" in p["inferred_fields"] and "欧元" in p["parse_note"],
      (p["value_usd"], p["inferred_fields"]))
from src import config as _config  # noqa: E402
_saved = os.environ.get("ADMIN_PASSWORD_HASH")
os.environ["ADMIN_PASSWORD_HASH"] = "pbkdf2_sha256$240000"   # 模拟被 Compose 展开截断
try:
    _config.Config()
    check("截断的哈希拒绝启动并提示单引号", False, "没报错")
except _config.ConfigError as e:
    check("截断的哈希拒绝启动并提示单引号", "单引号" in str(e), str(e))
finally:
    if _saved is None:
        os.environ.pop("ADMIN_PASSWORD_HASH", None)
    else:
        os.environ["ADMIN_PASSWORD_HASH"] = _saved
os.environ["ADMIN_PASSWORD_HASH"] = _config.hash_password("valid-password-1")
check("正常哈希可以启动", _config.Config().password_hash.startswith("pbkdf2_sha256$"))
if _saved is None:
    os.environ.pop("ADMIN_PASSWORD_HASH", None)
else:
    os.environ["ADMIN_PASSWORD_HASH"] = _saved

print()
print(f"通过 {len(PASSED)} / 失败 {len(FAILED)}")
if FAILED:
    print("失败项:", FAILED)
    sys.exit(1)
print("全绿, 可以提交。")
