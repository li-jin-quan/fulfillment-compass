"""识别和清洗共用的字符范围。"""

import re

HAN = (
    r"\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\U00020000-\U0002ee5f\U0002f800-\U0002fa1f\U00030000-\U000323af"
)
LINE_BREAKS = r"\r\n\v\f\x85\u2028\u2029"
SPACE = rf"[^\S{LINE_BREAKS}]"
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
PLACEHOLDER = re.compile(r"\[[A-Z]+_\d+\]")
