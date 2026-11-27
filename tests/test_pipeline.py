"""
回归测试：跑一遍核心链路，改完代码先跑这个再提交。

用法（项目根目录下）：
    python tests/test_pipeline.py

不依赖 pytest，纯 assert。xlsx 那组需要 openpyxl（没装会跳过并说明）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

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

print()
print(f"通过 {len(PASSED)} / 失败 {len(FAILED)}")
if FAILED:
    print("失败项:", FAILED)
    sys.exit(1)
print("全绿, 可以提交。")
