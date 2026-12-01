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
                              大小写不敏感的子串匹配; 空串和长度 < 4 的忽略。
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
from dataclasses import dataclass, field


class EgressBlocked(Exception):
    def __init__(self, reason: str, record=None):
        super().__init__(reason)
        self.record = record


@dataclass
class EgressRecord:
    ts: float
    dest: str
    kind: str
    bytes: int
    sha256: str
    preview: str
    findings: dict = field(default_factory=dict)
    blocked: bool = False
    reason: str = ""


class EgressGate:
    def __init__(self, secrets=(), numeric_secrets=(), allow_kinds=()):
        raise NotImplementedError

    def check(self, payload, dest: str, kind: str):
        raise NotImplementedError

    def summary(self) -> dict:
        raise NotImplementedError
