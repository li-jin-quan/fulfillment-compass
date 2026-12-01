"""
解析 agent：把顾客写的一大段话拆成结构化数据。

本地规则解析, 不接大模型, 谁都能直接跑。agent 模式下模型只看到脱敏后的原话和档位,
精确数值一律从这里取, 留在本地。

几条规矩：
  - 品类按"最长关键词"匹配: "移动电源"必须赢过"电源", "充电宝"必须赢过"充电"。
    移动电源 / 充电宝是锂电池, 认成充电器会漏掉 UN38.3, 这是会扣货的错。
  - 带电判断拿不准就按带电算, 宁可保守。
  - 认不出来就用默认值, 但必须写进 inferred_fields, 页面和 agent 都会据此追问, 不能悄悄用。
"""
import re

# 关键词 -> 品类。匹配时取命中的最长关键词; 一样长按这里的先后顺序。
CATEGORY_HINTS = {
    "蓝牙耳机": "耳机", "耳机": "耳机", "耳麦": "耳机",
    "earbuds": "耳机", "earphone": "耳机", "headphone": "耳机", "headset": "耳机", "tws": "耳机",
    "移动电源": "锂电池", "充电宝": "锂电池", "power bank": "锂电池", "powerbank": "锂电池",
    "锂电池": "锂电池", "电池": "锂电池", "锂": "锂电池",
    "充电器": "充电器", "充电头": "充电器", "适配器": "充电器", "电源": "充电器", "充电": "充电器", "charger": "充电器",
    "服装": "服装", "t恤": "服装", "上衣": "服装", "裤子": "服装", "卫衣": "服装", "外套": "服装",
    "羽绒服": "服装", "夹克": "服装", "jacket": "服装", "t-shirt": "服装",
    "玩具": "玩具", "盲盒": "玩具", "积木": "玩具", "毛绒": "玩具",
    "家具": "家具", "桌子": "家具", "椅子": "家具", "架子": "家具", "沙发": "家具",
    "鞋": "鞋靴", "靴": "鞋靴", "拖鞋": "鞋靴",
    "口红": "化妆品", "面膜": "化妆品", "精华": "化妆品", "粉底": "化妆品", "香水": "化妆品",
    "灯具": "LED灯具", "灯带": "LED灯具", "灯": "LED灯具",
    "手机壳": "手机配件", "保护壳": "手机配件", "钢化膜": "手机配件", "手机支架": "手机配件",
    "保温杯": "杯子", "水杯": "杯子", "杯": "杯子",
}

# 哪些品类默认带电(内置电池也算带电)
BATTERY_CATEGORIES = {"耳机", "充电器", "锂电池", "LED灯具"}
BATTERY_WORDS = ["带电", "内置电池", "电池", "锂", "无线充", "mah"]

# 时效词: 句子里出现这些就算加急, 渠道权重会往时效偏
URGENT_WORDS = ["急", "加急", "尽快", "赶", "时效要求高", "越快越好"]

DESTINATIONS = ["美国", "欧盟", "欧洲", "英国", "德国", "法国", "日本", "东南亚", "新加坡", "加拿大", "中东", "澳洲"]
DEFAULT_DESTINATION = "美国"
DEFAULT_VALUE_USD = 50000.0
DEFAULT_WEIGHT_KG = 200.0
DEFAULT_QUANTITY = 1000
CNY_PER_USD = 7.12   # 人民币货值换美元用, 与 data/fx_snapshot.json 的快照一致

_NUM = r"(\d+(?:,\d{3})*(?:\.\d+)?)"
_SCALE = r"(万|w|W|k|K)?"


def _to_number(num: str, scale: str | None) -> float:
    n = float(num.replace(",", ""))
    if scale in ("万", "w", "W"):
        n *= 10000
    elif scale in ("k", "K"):
        n *= 1000
    return n


def detect_category(text: str) -> str:
    low = text.lower()
    best, best_len = "普货", 0
    for hint, cat in CATEGORY_HINTS.items():
        if hint in low and len(hint) > best_len:
            best, best_len = cat, len(hint)
    return best


def detect_battery(text: str, category: str) -> bool:
    if category in BATTERY_CATEGORIES:
        return True
    low = text.lower()
    return any(w in low for w in BATTERY_WORDS)


def detect_urgent(text: str) -> bool:
    return any(w in text for w in URGENT_WORDS)


def detect_destination(text: str):
    for r in DESTINATIONS:
        if r in text:
            return r
    return None


_MONEY = re.compile(
    r"(US\$|\$|USD|RMB|CNY|EUR|GBP|JPY|¥|￥|€|£)?\s*" + _NUM + r"\s*" + _SCALE +
    r"\s*(美元|美金|USD|usd|人民币|欧元|英镑|日元|港币|元|块|RMB|CNY|EUR|eur|GBP|JPY)?")
_VALUE_KW = re.compile(r"(货值|价值|总价|总额|货款|value)\s*[:：]?\s*(约|大约|大概)?\s*$", re.I)
_BUDGET_KW = re.compile(r"(预算|运费控制在|运费不超过|运费不超|运费上限|budget)[^\d\n]{0,6}$", re.I)
_BUDGET_AFTER = re.compile(r"\s*(的)?(运费)?预算")
# 单价: 前面有"单价/每件…"或后面跟"/件、/箱、/kg…"。"一件T恤 30美元" 里的"一件"是数量不是单价词, 不算
_UNIT_KW = re.compile(r"(单价|每件|每个|每台|每套|每双|每支|每箱|unit\s*price|each|per\s*unit|@)[^\d\n]{0,4}$", re.I)
_UNIT_AFTER = re.compile(r"\s*(/|每)\s*(件|个|台|套|双|支|只|箱|托|打|卷|米|kg|公斤|千克|pcs|pc|unit|set|ctn|carton)"
                         r"|\s*(each|per\s*unit)", re.I)
_CNY_MARKS = {"RMB", "CNY", "¥", "￥", "人民币", "元", "块"}
# 其他外币没有可靠汇率快照: 不换算, 当作"货值待确认"交给 agent 追问
_FOREIGN_MARKS = {"EUR", "€", "欧元", "GBP", "£", "英镑", "JPY", "日元", "港币"}


def _amounts(text: str) -> list:
    """句子里所有金额: [(种类 value/budget, 美元金额, 说明)]。
    只认带币种、或紧跟在 货值/预算 这类关键词后面的数字; 1000件、200kg 这种不算。"""
    out = []
    for m in _MONEY.finditer(text):
        prefix, num, scale, suffix = m.group(1), m.group(2), m.group(3), m.group(4)
        before = text[max(0, m.start() - 12):m.start()]
        is_budget = bool(_BUDGET_KW.search(before) or _BUDGET_AFTER.match(text[m.end():]))
        is_unit = bool(_UNIT_KW.search(before) or _UNIT_AFTER.match(text[m.end():]))
        is_value_kw = bool(_VALUE_KW.search(before))
        if not (prefix or suffix or is_budget or is_value_kw or is_unit):
            continue
        amount = _to_number(num, scale)
        note = ""
        pre = (prefix or "").strip()
        suf = (suffix or "").strip()
        if pre.upper() in _FOREIGN_MARKS or pre in _FOREIGN_MARKS or suf.upper() in _FOREIGN_MARKS \
                or suf in _FOREIGN_MARKS:
            out.append(("foreign", amount, f"金额币种是 {pre or suf}, 没有可靠汇率, 未换算; 请确认美元货值"))
            continue
        if pre.upper() in _CNY_MARKS or pre in _CNY_MARKS or suf in _CNY_MARKS:
            amount = round(amount / CNY_PER_USD, 2)
            note = f"人民币按 {CNY_PER_USD} 折美元"
        out.append(("budget" if is_budget else ("unit" if is_unit and not is_value_kw else "value"), amount, note))
    return out


def detect_value(text: str):
    """整票货值。返回 (美元, 说明); 认不出返回 (None, "")。$30,000 / 5万美元 / 货值19000 USD / 20万元 都认。
    "单价20美元" 是单价不是货值; 只有单价时按 单价 × 数量 估算并写明。"""
    amounts = _amounts(text)
    for kind, amount, note in amounts:
        if kind == "value":
            return amount, note
    unit = next(((a, n) for k, a, n in amounts if k == "unit"), None)
    qty = detect_quantity(text)
    if unit and qty:
        note = "货值按单价 × 数量估算" + (f"; {unit[1]}" if unit[1] else "")
        return round(unit[0] * qty, 2), note
    foreign = next((n for k, a, n in amounts if k == "foreign"), "")
    return None, foreign


def detect_budget(text: str):
    """运费预算: "运费预算不超$11,000" / "预算1.1万美元" / "运费控制在 8000 美元以内"。"""
    for kind, amount, _ in _amounts(text):
        if kind == "budget":
            return amount
    return None


def detect_weight(text: str):
    m = re.search(_NUM + r"\s*(kg|KG|Kg|kgs|公斤|千克)", text)
    if m:
        return float(m.group(1).replace(",", ""))
    m = re.search(_NUM + r"\s*(吨|t\b|T\b)", text)
    if m:
        return float(m.group(1).replace(",", "")) * 1000
    return None


def detect_quantity(text: str):
    m = re.search(r"(\d+(?:,\d{3})*)\s*(件|个|台|双|套|支|只|箱|pcs|PCS|Pcs|set|sets)", text)
    return int(m.group(1).replace(",", "")) if m else None


def detect_exclusions(text: str) -> list:
    """用户明说不要的运输方式。"""
    out = []
    for mode, words in {"空运": ["不要空运", "别走空运", "不走空运", "不坐飞机"],
                        "海运": ["不要海运", "别走海运", "不走海运"],
                        "铁路": ["不要铁路", "别走铁路", "不走铁路"],
                        "商业快递": ["不要快递", "别走快递", "不走快递"]}.items():
        if any(w in text for w in words):
            out.append(mode)
    return out


def parse(text: str) -> dict:
    """主入口: 返回结构化货物画像。认不出的字段用默认值并写进 inferred_fields。"""
    text = text or ""
    inferred = []
    category = detect_category(text)

    value, value_note = detect_value(text)
    if value is None:
        value = DEFAULT_VALUE_USD
        inferred.append("value_usd")
    weight = detect_weight(text)
    if weight is None:
        weight = DEFAULT_WEIGHT_KG
        inferred.append("weight_kg")
    qty = detect_quantity(text)
    if qty is None:
        qty = DEFAULT_QUANTITY
        inferred.append("quantity")
    dest = detect_destination(text)
    if dest is None:
        dest = DEFAULT_DESTINATION
        inferred.append("destination")

    profile = {
        "raw": text,
        "category": category,
        "has_battery": detect_battery(text, category),
        "urgent": detect_urgent(text),
        "destination": dest,
        "value_usd": value,
        "weight_kg": weight,
        "quantity": qty,
        "freight_budget_usd": detect_budget(text),
        "exclude_modes": detect_exclusions(text),
        "inferred_fields": inferred,
        "parse_note": "本地关键词解析; 未识别字段用了默认值, 见 inferred_fields"
                      + (f"; {value_note}" if value_note else ""),
    }
    return profile
