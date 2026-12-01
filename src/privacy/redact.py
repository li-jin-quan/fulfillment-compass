"""
脱敏与还原。

接口约定：

    ALL_KINDS = pii.KINDS

    class Vault:
        占位符 -> (类型, 原文) 的映射。只活在单次请求内存里, 不落盘、不进日志。
        def put(self, kind: str, original: str) -> str
            同一个 (kind, original) 永远返回同一个占位符; 新的按类型编号: [COMPANY_1] [COMPANY_2] [PHONE_1] ...
        def original(self, placeholder: str) -> str | None
        def kind_of(self, placeholder: str) -> str | None
        def placeholders(self, kind: str | None = None) -> list[str]   # 按创建顺序
        def __len__(self) -> int
        def __repr__(self) -> str
            只能显示每种类型的数量, 例如 "Vault(COMPANY=1, PHONE=2)", 绝不包含任何原文。
        __str__ 同 __repr__。

    @dataclass
    class Redacted:
        text: str               # 脱敏后的文本
        vault: Vault
        counts: dict[str, int]  # 类型 -> 本次替换的处数（按出现次数, 不是去重后的个数）
        def __repr__(self): 不包含 vault 里的原文（可以包含 text 和 counts）

    def redact(text: str, kinds=ALL_KINDS, vault: Vault | None = None) -> Redacted
        用 pii.scan 找出命中, 只替换 kinds 里的类型。
        传入 vault 时在它上面继续编号（同一次运行里多段文本共用一张表）。
        原文里本来就长得像占位符的片段（正则 \\[[A-Z]+_\\d+\\]）先把方括号换成全角 ［ ］, 避免和真占位符混淆。
        非 str 输入当作 "" 处理。

    def rehydrate(text: str, vault: Vault, allow_kinds) -> str
        只把 allow_kinds 里类型的占位符还原成原文; 其他占位符原样保留; vault 里没有的占位符原样保留。
        还原只应发生在最终响应组装阶段（调用方负责）, 本函数不做任何日志。
"""
from dataclasses import dataclass, field
from threading import Lock

from . import pii
from ._util import PLACEHOLDER

ALL_KINDS = pii.KINDS


class Vault:
    def __init__(self):
        self._originals = {}
        self._placeholders = {}
        self._counts = {}
        self._lock = Lock()

    def put(self, kind: str, original: str) -> str:
        if kind not in ALL_KINDS:
            raise ValueError("敏感信息类型无效")
        if not isinstance(original, str):
            raise TypeError("原文必须为字符串")
        entry = (kind, original)
        with self._lock:
            placeholder = self._placeholders.get(entry)
            if placeholder is None:
                self._counts[kind] = self._counts.get(kind, 0) + 1
                placeholder = f"[{kind}_{self._counts[kind]}]"
                self._placeholders[entry] = placeholder
                self._originals[placeholder] = entry
            return placeholder

    def original(self, placeholder: str) -> str | None:
        return self._originals.get(placeholder, (None, None))[1]

    def kind_of(self, placeholder: str) -> str | None:
        return self._originals.get(placeholder, (None, None))[0]

    def placeholders(self, kind: str | None = None) -> list[str]:
        with self._lock:
            return [key for key, entry in self._originals.items() if kind is None or entry[0] == kind]

    def __len__(self) -> int:
        return len(self._originals)

    def __repr__(self) -> str:
        with self._lock:
            counts = ", ".join(f"{kind}={self._counts[kind]}" for kind in ALL_KINDS if kind in self._counts)
        return f"Vault({counts})"

    __str__ = __repr__


@dataclass
class Redacted:
    text: str = field(repr=False)
    vault: Vault
    counts: dict[str, int] = field(default_factory=dict)


def redact(text: str, kinds=ALL_KINDS, vault: Vault | None = None) -> Redacted:
    if not isinstance(text, str):
        text = ""
    if vault is None:
        vault = Vault()
    kinds = frozenset(kinds)
    text = PLACEHOLDER.sub(lambda match: f"［{match[0][1:-1]}］", text)
    parts = []
    counts = {}
    start = 0
    for hit in pii.scan(text):
        if hit.kind in kinds:
            parts.extend((text[start:hit.start], vault.put(hit.kind, hit.text)))
            counts[hit.kind] = counts.get(hit.kind, 0) + 1
            start = hit.end
    parts.append(text[start:])
    return Redacted("".join(parts), vault, counts)


def rehydrate(text: str, vault: Vault, allow_kinds) -> str:
    if not isinstance(text, str):
        return ""
    allow_kinds = frozenset(allow_kinds)

    def restore(match):
        token = match[0]
        if vault.kind_of(token) in allow_kinds:
            original = vault.original(token)
            if original is not None:
                return original
        return token

    return PLACEHOLDER.sub(restore, text)
