"""
解析 agent：把顾客写的一大段话拆成结构化数据。

现在先用关键词凑合着认, 不接大模型, 这样谁都能直接跑。
以后想换成大模型来认, 只改这个文件就行, 外面怎么调用不用动。

带电判断挺重要: 带电的货能走的渠道少一多半, 认错会推荐出不存在的路线。
拿不准就按带电算, 宁可保守。
"""
import re

CATEGORY_HINTS = {
    "蓝牙耳机": "耳机", "耳机": "耳机", "耳麦": "耳机",
    "充电": "充电器", "适配器": "充电器", "电源": "充电器",
    "电池": "锂电池", "锂": "锂电池", "移动电源": "锂电池",
    "服装": "服装", "T恤": "服装", "上衣": "服装", "裤子": "服装", "卫衣": "服装", "外套": "服装", "羽绒服": "服装", "夹克": "服装", "JACKET": "服装",
    "耳机": "耳机", "earbuds": "耳机", "earphone": "耳机", "headset": "耳机", "TWS": "耳机",
    "玩具": "玩具", "盲盒": "玩具", "积木": "玩具",
    "家具": "家具", "桌子": "家具", "椅子": "家具", "架子": "家具",
    "鞋": "鞋靴", "靴": "鞋靴", "拖鞋": "鞋靴",
    "口红": "化妆品", "面膜": "化妆品", "精华": "化妆品", "粉底": "化妆品", "香水": "化妆品",
    "灯": "LED灯具", "灯具": "LED灯具", "灯带": "LED灯具",
    "手机壳": "手机配件", "保护壳": "手机配件", "钢化膜": "手机配件", "支架": "手机配件",
}

# 哪些品类默认带电(内置电池也算带电)
BATTERY_CATEGORIES = {"耳机", "充电器", "锂电池", "手机配件", "LED灯具"}

# 时效词: 句子里出现这些就算加急, 渠道权重会往时效偏
URGENT_WORDS = ["急", "加急", "尽快", "赶", "时效要求高", "越快越好"]


def detect_category(text: str) -> str:
    for hint, cat in CATEGORY_HINTS.items():
        if hint in text:
            return cat
    return "普货"


def detect_battery(text: str, category: str) -> bool:
    if category in BATTERY_CATEGORIES:
        return True
    return any(w in text for w in ["带电", "内置电池", "电池", "锂", "无线充"])


def detect_urgent(text: str) -> bool:
    return any(w in text for w in URGENT_WORDS)


def detect_destination(text: str) -> str:
    regions = ["美国", "欧盟", "欧洲", "英国", "德国", "法国", "日本", "东南亚", "新加坡", "加拿大", "中东", "澳洲"]
    for r in regions:
        if r in text:
            return r
    return "美国"  # demo 默认值


def detect_value(text: str) -> float:
    m = re.search(r"(?:货值|价值)\s*(\d+(?:\.\d+)?)\s*(万|w)?\s*(?:美元|usd|\$)?", text, re.I)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*万\s*(?:美元|usd)", text, re.I)
        if m:
            return float(m.group(1)) * 10000
        return 50000.0  # demo 默认
    n = float(m.group(1))
    if m.group(2) in ("万", "w"):
        n *= 10000
    return n


def detect_weight(text: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(kg|公斤|千克|kgs)", text, re.I)
    return float(m.group(1)) if m else 200.0


def detect_quantity(text: str) -> int:
    m = re.search(r"(\d+)\s*(件|个|台|双|套|pcs|set)", text, re.I)
    return int(m.group(1)) if m else 1000


def parse(text: str) -> dict:
    """主入口: 返回结构化货物画像。"""
    missing = []
    category = detect_category(text)
    profile = {
        "raw": text,
        "category": category,
        "has_battery": detect_battery(text, category),
        "urgent": detect_urgent(text),
        "destination": detect_destination(text),
        "value_usd": detect_value(text),
        "weight_kg": detect_weight(text),
        "quantity": detect_quantity(text),
    }
    # 标记哪些字段是猜的默认值, 前端好提示用户补
    if "货值" not in text and "价值" not in text:
        missing.append("value_usd")
    if not re.search(r"\d+\s*(kg|公斤|千克)", text, re.I):
        missing.append("weight_kg")
    profile["inferred_fields"] = missing
    profile["parse_note"] = "demo 关键词解析; 未识别字段用了默认值, 见 inferred_fields"
    return profile
