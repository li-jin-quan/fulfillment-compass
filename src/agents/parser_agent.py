"""
解析 Agent (教练实现)
自然语言货物描述 -> 结构化货物画像

demo 阶段用关键词/正则解析, 不依赖 LLM。
后续可替换为 LLM 抽取, 但输入输出契约保持不变。
"""
import re

CATEGORY_HINTS = {
    "耳机": "耳机", "蓝牙耳机": "耳机", "耳麦": "耳机",
    "充电": "充电器", "适配器": "充电器", "电源": "充电器",
    "电池": "锂电池", "锂电池": "锂电池", "移动电源": "锂电池",
    "服装": "服装", "T恤": "服装", "上衣": "服装", "裤子": "服装",
}


def detect_category(text: str) -> str:
    for hint, cat in CATEGORY_HINTS.items():
        if hint in text:
            return cat
    return "普货"


def detect_destination(text: str) -> str:
    regions = ["美国", "欧盟", "欧洲", "英国", "德国", "法国", "日本", "东南亚", "新加坡", "加拿大"]
    for r in regions:
        if r in text:
            return r
    return "美国"  # demo 默认值


def detect_value(text: str) -> float:
    m = re.search(r"(?:货值|价值|货值约)\s*(\d+(?:\.\d+)?)\s*(万|w)?\s*(?:美元|usd|\$)?", text, re.I)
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
    m = re.search(r"(\d+)\s*(件|个|台|pcs|set)", text, re.I)
    return int(m.group(1)) if m else 1000


def parse(text: str) -> dict:
    """主入口: 返回结构化货物画像。"""
    missing = []
    profile = {
        "raw": text,
        "category": detect_category(text),
        "destination": detect_destination(text),
        "value_usd": detect_value(text),
        "weight_kg": detect_weight(text),
        "quantity": detect_quantity(text),
    }
    # 标记 demo 默认值(未从文本明确解析的), 便于前端提示用户补全
    if "货值" not in text and "价值" not in text:
        missing.append("value_usd")
    if not re.search(r"\d+\s*(kg|公斤|千克)", text, re.I):
        missing.append("weight_kg")
    profile["inferred_fields"] = missing
    profile["parse_note"] = "demo 关键词解析; 未识别字段用了默认值, 见 inferred_fields"
    return profile
