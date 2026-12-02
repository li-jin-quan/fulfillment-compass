"""
出站口。所有发往外部模型、知乎接口的内容, 必须先调 EgressGate.check。

接口约定：

    class EgressBlocked(Exception):
        .record 属性指向那条 blocked=True 的 EgressRecord。
        str(异常) 只写原因, 不能包含命中的机密原文。

    @dataclass
    class EgressRecord:
        ts: float            # time.time()
        dest: str            # 去哪, 比如 "llm" / "zhihu"
        kind: str            # 干什么, 比如 "agent_step" / "zhihu_search"
        bytes: int           # 实际发出内容（脱敏后序列化）的 UTF-8 字节数; 被拦截时为 0
        sha256: str          # 实际发出内容的 sha256 十六进制; 被拦截时为 ""
        preview: str         # 实际发出内容的前 2000 个字符; 被拦截时为 ""
        findings: dict       # 类型 -> 处数（本次脱敏替换的个人信息; 拦截时也要填机密命中: "SECRET" / "SECRET_NUMBER"）
        blocked: bool
        reason: str          # 中文短句。不能包含机密原文

    class EgressGate:
        def __init__(self, secrets=(), numeric_secrets=(), allow_kinds=()):
            secrets:          绝不能出站的字符串（金丝雀串、私有渠道真名、规则内部备注…）。
                              大小写不敏感的子串匹配; 空串和长度 < 2 的忽略
                              （UPS / DHL / SF 这类 2-3 字承运商名必须能拦住）。
            numeric_secrets:  绝不能出站的数值（底价、返点率…）。在序列化后的文本里找独立数字
                              （前后不紧挨数字或小数点）, 按数值相等判断: 33.17 命中 "33.17"、"33.170"、"33.17%",
                              不命中 "133.17"、"33.175"、"3317"。
            allow_kinds:      允许原样出站的个人信息类型（默认空 = 全部脱敏）。
        records: list[EgressRecord]   # 每次 check 追加一条（含被拦截的）

        def check(self, payload, dest: str, kind: str):
            payload 是可 JSON 序列化的 dict / list / str / 数字 / 布尔 / None。
            1. 序列化: json.dumps(payload, ensure_ascii=False, sort_keys=True)。不能序列化就抛 TypeError。
            2. 序列化文本里出现任一 secrets 或 numeric_secrets -> 追加 blocked 记录, 抛 EgressBlocked。
            3. 否则对所有字符串叶子做 redact（不在 allow_kinds 里的类型）; dict 的键不动; 非字符串叶子不动。
            4. 返回 (脱敏后的 payload, 记录)。脱敏后 payload 与输入结构相同。
            绝不修改传入的 payload。
            同一个 gate 的多次 check 共用一张 Vault（占位符编号连续）, 通过 gate.vault 可取到（只给本地还原用）。

        def summary(self) -> dict
            {"calls": 次数, "blocked": 拦截次数, "bytes": 总字节, "findings": {类型: 总处数}}
"""
import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .redact import ALL_KINDS, Vault, redact


class EgressBlocked(Exception):
    def __init__(self, reason: str, record=None):
        super().__init__(reason)
        self.record = record


@dataclass
class EgressRecord:
    ts: float
    dest: str = field(repr=False)
    kind: str = field(repr=False)
    bytes: int
    sha256: str
    preview: str = field(repr=False)
    findings: dict = field(default_factory=dict)
    blocked: bool = False
    reason: str = ""


_NUMBER = re.compile(r"(?<![\d.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?(?![\d.])")


def _serialize(payload):
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return text, text.encode("utf-8")
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise TypeError("内容无法序列化为 UTF-8 JSON") from None


def _decimal(value):
    try:
        number = Decimal(str(value) if isinstance(value, float) else value)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


class EgressGate:
    def __init__(self, secrets=(), numeric_secrets=(), allow_kinds=()):
        self._secrets = set()
        for secret in secrets:
            if isinstance(secret, str) and len(secret) >= 2:
                self._secrets.add(secret.casefold())
                self._secrets.add(json.dumps(secret, ensure_ascii=False)[1:-1].casefold())
        self._numeric_secrets = {
            number for value in numeric_secrets
            if isinstance(value, (int, float, str, Decimal)) and not isinstance(value, bool)
            and (number := _decimal(value)) is not None
        }
        allowed = frozenset(allow_kinds)
        self._kinds = tuple(kind for kind in ALL_KINDS if kind not in allowed)
        self.records: list[EgressRecord] = []
        self.vault = Vault()

    def _secret_findings(self, text: str) -> dict[str, int]:
        findings = {}
        if self._secrets:
            folded = text.casefold()
            count = sum(folded.count(secret) for secret in self._secrets)
            if count:
                findings["SECRET"] = count
        if self._numeric_secrets:
            count = sum(_decimal(match[0]) in self._numeric_secrets for match in _NUMBER.finditer(text))
            if count:
                findings["SECRET_NUMBER"] = count
        return findings

    def _redact_leaves(self, value, findings):
        if isinstance(value, str):
            result = redact(value, self._kinds, self.vault)
            findings.update(result.counts)
            return result.text
        if isinstance(value, dict):
            return {key: self._redact_leaves(item, findings) for key, item in value.items()}
        if isinstance(value, list):
            return [self._redact_leaves(item, findings) for item in value]
        if isinstance(value, tuple):
            return tuple(self._redact_leaves(item, findings) for item in value)
        return value

    def check(self, payload, dest: str, kind: str):
        original, _ = _serialize(payload)
        findings = self._secret_findings(original)
        if findings:
            reason = "命中禁止出站的机密"
            record = EgressRecord(time.time(), dest, kind, 0, "", "", findings, True, reason)
            self.records.append(record)
            raise EgressBlocked(reason, record)

        counts = Counter()
        safe = self._redact_leaves(payload, counts)
        text, encoded = _serialize(safe)
        record = EgressRecord(time.time(), dest, kind, len(encoded), hashlib.sha256(encoded).hexdigest(),
                              text[:2000], dict(counts))
        self.records.append(record)
        return safe, record

    def summary(self) -> dict:
        records = self.records.copy()
        findings = Counter()
        for record in records:
            findings.update(record.findings)
        return {"calls": len(records), "blocked": sum(record.blocked for record in records),
                "bytes": sum(record.bytes for record in records), "findings": dict(findings)}
