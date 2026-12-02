"""
白名单字段与数值档位：决定模型"能看到什么"。

接口约定：

    SAFE_FIELDS = ("product_name", "material", "use", "spec", "category",
                   "destination", "has_battery", "urgent")

    def safe_item(fields: dict) -> tuple[dict, list[str]]
        只保留 SAFE_FIELDS 里的键, 其余键全部丢弃（包括 value_usd / weight_kg / quantity / unit_price / raw 等）。
        字符串字段：
          1. pii.scan 命中的片段整段删掉（不是换占位符, 是删掉）;
          2. 删掉控制字符; 只保留 汉字、英文字母、数字、空格和 - _ . / ( ) （ ） % + 这些字符;
          3. 连续空白压成一个空格, 去首尾空白;
          4. 截断到 40 个字符;
          5. 处理完是空串就不放进结果。
        布尔字段 has_battery / urgent：True、1、"true"、"yes"、"是"（大小写不敏感）为 True, 其他一律 False。
        非 dict 输入返回 ({}, ["输入不是字典"])。
        第二个返回值是说明清单（中文短句）, 每丢弃一个键或删掉一段敏感片段写一条, 说明里不能出现被删的原文,
        例如 "丢弃字段 value_usd"、"product_name 删除 1 处 COMPANY"。
        不修改传入的 dict。

    def bucket(kind: str, value) -> str
        把精确数值变成档位文字。区间左闭右开。value 为 None / 非数字 / 负数 / NaN 时返回 "未知"。
        kind 不认识时返回 "未知"。
          "value_usd" 和 "budget_usd":  <5000 "<$5k" | <20000 "$5k–20k" | <50000 "$20k–50k" | <100000 "$50k–100k"
                                        | <500000 "$100k–500k" | 其余 "≥$500k"
          "weight_kg":                  <50 "<50kg" | <200 "50–200kg" | <500 "200–500kg" | <2000 "500kg–2t" | 其余 "≥2t"
          "quantity":                   <100 "<100" | <1000 "100–1k" | <10000 "1k–10k" | 其余 "≥10k"
        （区间里的连接号是 en dash "–", 大于等于号是 "≥"）

    def mask_numbers(text: str) -> str
        把文本里剩下的精确数量、重量和长数字换成通用标记（在 redact 之后调用, 金额已经是占位符了）：
          数字 + 重量单位 (kg|KG|Kg|kgs|公斤|千克|吨|t|T, 数字和单位之间可有空格) -> "[WEIGHT]"
          数字 + 数量单位 (件|个|台|套|支|双|只|箱|托|pcs|PCS|Pcs|pc|sets|set) -> "[QTY]"
          （单位规则优先于下面的"紧挨字母不动", 所以 "2000PCS" -> "[QTY]"; 但英文单位后面若紧跟英文字母或汉字就不算单位,
            例如 "500T恤" 里的 T、"20000mAh" 里都没有单位, 保持原样）
          其余独立的 3 位及以上数字（可带千分位或小数） -> "[NUM]"
        不动的：1–2 位数字（"7天"、"30%"）; 紧挨英文字母的数字（"UN38.3"、"20000mAh"、"TWS-X1"、"500T恤"）;
               形如 HS 编码的 dddd.dd 或 dddd.dd.dddd; 已有的占位符 [XXX_n]。
        非 str 输入返回 ""。

    @dataclass
    class SafeText:
        text: str               # 可以给模型看的原话
        redacted: redact.Redacted   # 本地还原用（含 vault）
        counts: dict[str, int]  # 同 redacted.counts

    def safe_text(text: str, max_len: int = 600, vault=None) -> SafeText
        redact(全部类型, 传入的 vault) -> mask_numbers -> 截断到 max_len。
"""
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from numbers import Real

from . import pii, redact
from ._util import HAN, NUMBER, PLACEHOLDER, SPACE

SAFE_FIELDS = ("product_name", "material", "use", "spec", "category",
               "destination", "has_battery", "urgent")


_BOOLEAN_FIELDS = ("has_battery", "urgent")
_DISCARDED_FIELD_NAMES = ("value_usd", "budget_usd", "weight_kg", "quantity", "unit_price", "raw")
_SAFE_CHAR = re.compile(rf"[{HAN}A-Za-z\d \-_.()/（）%+]")


def safe_item(fields: dict) -> tuple[dict, list[str]]:
    if not isinstance(fields, dict):
        return {}, ["输入不是字典"]

    result = {}
    notes = []
    for key, value in fields.items():
        if key not in SAFE_FIELDS:
            notes.append(f"丢弃字段 {key}" if key in _DISCARDED_FIELD_NAMES else "丢弃一个非白名单字段")
            continue
        if key in _BOOLEAN_FIELDS:
            result[key] = (
                value is True
                or (type(value) is int and value == 1)
                or (isinstance(value, str) and value.casefold() in ("true", "yes", "是"))
            )
            continue
        if not isinstance(value, str):
            notes.append(f"丢弃非字符串字段 {key}")
            continue

        parts = []
        start = 0
        for hit in pii.scan(value):
            parts.append(value[start:hit.start])
            start = hit.end
            notes.append(f"{key} 删除 1 处 {hit.kind}")
        parts.append(value[start:])
        cleaned = "".join(
            " " if char.isspace() else char
            for char in "".join(parts)
            if not unicodedata.category(char).startswith("C") and (char.isspace() or _SAFE_CHAR.fullmatch(char))
        )
        cleaned = " ".join(cleaned.split())[:40]
        if cleaned:
            result[key] = cleaned
        else:
            notes.append(f"丢弃清洗后为空的字段 {key}")
    return result, notes


_USD_BUCKETS = ((5000, "<$5k"), (20000, "$5k–20k"), (50000, "$20k–50k"),
                (100000, "$50k–100k"), (500000, "$100k–500k"))
_BUCKETS = {
    "value_usd": (_USD_BUCKETS, "≥$500k"),
    "budget_usd": (_USD_BUCKETS, "≥$500k"),
    "weight_kg": (((50, "<50kg"), (200, "50–200kg"), (500, "200–500kg"), (2000, "500kg–2t")), "≥2t"),
    "quantity": (((100, "<100"), (1000, "100–1k"), (10000, "1k–10k")), "≥10k"),
}


def bucket(kind: str, value) -> str:
    if not isinstance(kind, str) or kind not in _BUCKETS:
        return "未知"
    if not isinstance(value, (Real, Decimal)) or isinstance(value, bool):
        return "未知"
    is_nan = value.is_nan() if isinstance(value, Decimal) else value != value
    if is_nan or value < 0:
        return "未知"
    limits, last = _BUCKETS[kind]
    for limit, name in limits:
        if value < limit:
            return name
    return last


_NUMBER_TOKEN = re.compile(
    rf"{PLACEHOLDER.pattern}|［[A-Z]+_\d+］|(?<![\d.])(?P<number>{NUMBER})"
)
_HS_DECIMAL = re.compile(r"\d{4}\.\d{2}")
_UNIT_RIGHT = rf"(?![A-Za-z{HAN}])"
# 多字母单位只要后面不是英文字母就算（"237kg发美国" 里的 kg 是单位）; 单字母 t 后面还不能是汉字（"500T恤"）
_LATIN_RIGHT = r"(?![A-Za-z])"
_UNITS = re.compile(
    rf"{SPACE}*(?:(?P<weight>公斤|千克|吨|(?ai:kgs?){_LATIN_RIGHT}|(?ai:t){_UNIT_RIGHT})"
    rf"|(?:件|个|台|套|支|双|只|箱|托|(?ai:pcs?|sets?){_LATIN_RIGHT}))"
)
_ASCII_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def mask_numbers(text: str) -> str:
    if not isinstance(text, str):
        return ""

    parts = []
    start = 0
    for token in _NUMBER_TOKEN.finditer(text):
        if token.start() < start or token["number"] is None:
            continue
        left, right = token.span()
        unit = _UNITS.match(text, right)
        if unit:
            parts.extend((text[start:left], "[WEIGHT]" if unit["weight"] else "[QTY]"))
            start = unit.end()
            continue
        if ((left > 0 and text[left - 1] in _ASCII_LETTERS)
                or (right < len(text) and text[right] in _ASCII_LETTERS)
                or (text[right:right + 1] == "." and text[right + 1:right + 2].isdecimal())
                or _HS_DECIMAL.fullmatch(token[0])):
            continue
        integer = token[0].partition(".")[0].replace(",", "")
        if len(integer) >= 3:
            parts.extend((text[start:left], "[NUM]"))
            start = right
    parts.append(text[start:])
    return "".join(parts)


@dataclass
class SafeText:
    text: str = field(repr=False)
    redacted: "redact.Redacted"
    counts: dict


def safe_text(text: str, max_len: int = 600, vault=None) -> SafeText:
    if not isinstance(max_len, int):
        raise TypeError("文本长度上限必须为整数")
    result = redact.redact(text, vault=vault)
    return SafeText(mask_numbers(result.text)[:max(0, max_len)], result, result.counts)
