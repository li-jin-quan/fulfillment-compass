"""
敏感信息识别。纯正则 + 校验位, 标准库实现, 不联网, 确定性。

接口约定（实现必须遵守）：

    KINDS = ("COMPANY", "PERSON", "PHONE", "EMAIL", "BANK", "USCC", "IDCARD",
             "TAXID", "DOCNO", "ADDRESS", "AMOUNT")

    @dataclass(frozen=True)
    class Finding:
        kind: str    # KINDS 之一
        start: int   # 在原文里的起点（含）
        end: int     # 终点（不含）, text == 原文[start:end]
        text: str

    def scan(text: str) -> list[Finding]
        返回互不重叠、按 start 升序的命中。任何 str（含空串、超长、奇怪字符）都不抛异常。
        非 str 输入返回 []。重叠时保留更长的那个; 一样长按 KINDS 里的先后顺序。

各类规则（下限要求, 可以更严但不能漏掉验收测试里的样例）：

  PHONE    国内手机 1[3-9] 开头 11 位（前后不能紧挨数字）, 可带 +86 / 86 前缀和 - 或空格分隔;
           国内固话 0 开头区号 2–3 位 + 可选 - + 7–8 位;
           国际号码必须以 + 开头: +区号 后面 7–14 位数字, 中间可有空格或 -。
  EMAIL    常规邮箱。
  BANK     13–19 位数字（可按 4 位一组用空格或 - 分隔）且通过 Luhn 校验;
           或者 "账号|账户|银行账号|卡号|Account No|Account|A/C|IBAN" 关键词后面跟着的
           8–34 位字母数字（命中的是号码本身, 不含关键词）;
           IBAN 格式 两位大写字母 + 两位数字 + 11–30 位大写字母数字。
  USCC     统一社会信用代码 18 位, 字符集 0-9 A-H J-N P-R T U W-Y, 第 18 位按 GB 32100-2015 校验。
  IDCARD   18 位身份证, 末位可为 X/x, 按 GB 11643 校验位。
  TAXID    美国 EIN: 两位数字-七位数字;
           "VAT|VAT No|EORI|税号|纳税人识别号|Tax ID|TIN" 关键词后的 8–20 位字母数字（命中号码本身）。
  COMPANY  中文: 2–30 个汉字/字母/数字/括号, 以 有限责任公司|股份有限公司|有限公司|集团|公司|工厂|厂|商行|贸易行 结尾;
           中文无后缀但带行业词: 2–8 个汉字 + (电子|科技|贸易|实业|进出口|商贸|制造|工贸|电器) 结尾（命中到行业词为止）;
           但行业词后面紧跟的是下列之一时不算（这是品名或普通说法, 不是公司）：
             秤 烟 表 琴 书 元件 元器件 产品 配件 器件 设备 标签 锁 钟 游戏 竞技 感 版 商务 手续 业务 许可 报关 退税 商品 货物 数据 额 件
           例: "帮深圳华诚电子李总" 命中 "帮深圳华诚电子"（后面是"李", 不在排除表里）; "家用电子秤" 不命中; "500台电子秤" 不命中
           （"电子"前面只有 1 个汉字）;
           英文: 1–6 个首字母大写的词 + 公司后缀 (Co., Ltd. | Co.,Ltd | Co. Ltd | Ltd | Limited | Inc | Inc. | LLC | L.L.C. |
                 GmbH | Corp | Corp. | Corporation | S.A. | S.r.l. | B.V. | Pte Ltd | Pte. Ltd. | PLC);
           关键词锚定: "卖方|买方|发货人|收货人|客户|供应商|Seller|Buyer|Shipper|Consignee|Exporter|Importer|Sold To|Bill To"
                       + 冒号（中英文）后到行尾或逗号/分号为止的内容（最多 60 字符）。
  PERSON   关键词锚定: "联系人|收件人|收货人|经办人|负责人|Attn|Attention|Contact|Contact Person" + 冒号后的
           2–4 个汉字, 或 1–4 个英文单词;
           称呼: 常见姓氏（至少包含 李 王 张 刘 陈 杨 黄 赵 吴 周 徐 孙 马 朱 胡 郭 何 林 罗 高 郑 梁 谢 宋 唐 许 韩 冯 邓 曹 彭 曾 萧 田 董 潘 袁 蔡 蒋 余 于 杜 叶 程 魏 苏 吕 丁 任 卢 姚 沈 钟 姜 崔 谭 陆 范 汪 廖 石 金 韦 贾 夏 付 方 邹 熊 白 孟 秦 邱 侯 江 尹 薛 闫 段 雷 龙 黎 史 陶 贺 毛 郝 顾 龚 邵 万 覃 武 钱 戴 严 欧 莫 孔 向 常 汤 康 易 乔 赖 文）
           + 可选一个汉字名 + (总|经理|先生|女士|小姐|老板|总监|主管)。
  DOCNO    关键词锚定: "提单号|运单号|订单号|合同号|发票号|报关单号|柜号|箱号|B/L No|B/L|BL No|AWB|MAWB|HAWB|PO No|PO#|PO|
           P.O.|Order No|Invoice No|Contract No|Container No"（大小写不敏感）+ 可选 [空格 : ： # . No.] 后的
           5–20 位字母数字或 -（命中号码本身）;
           集装箱号 4 个大写字母 + 7 位数字（不需要关键词）。
  ADDRESS  关键词锚定: "地址|收货地址|发货地址|Address|Addr" + 冒号后到行尾的内容（最多 80 字符, 命中地址本身）。
  AMOUNT   带币种的金额: (US$|\\$|USD|RMB|CNY|¥|￥|EUR|€) 前缀 + 数字（可有千分位、小数、万/k/K/w/W）;
           数字（可有千分位、小数、万/w） + (美元|美金|元|块|USD|RMB|CNY|EUR|欧元) 后缀;
           关键词锚定: "单价|总价|金额|货值|价值|总额|合计|预算|Unit Price|Price|Amount|Total|Value|Budget" 后面
           0–8 个非数字非换行字符内出现的数字（命中数字本身, 可带千分位小数和 万/w）。

明确不能误报（验收测试会查）：
  "1000件蓝牙耳机 200kg 加急 发美国" 没有任何命中;
  HS 编码 "8518.30.0000"、"UN38.3"、"2000 PCS"、"260 kg"、"20000mAh"、"TWS-X1" 都不能被识别成任何类型。
"""
import re
from dataclasses import dataclass, field

from ._util import HAN, LINE_BREAKS, NUMBER, SPACE

KINDS = ("COMPANY", "PERSON", "PHONE", "EMAIL", "BANK", "USCC", "IDCARD",
         "TAXID", "DOCNO", "ADDRESS", "AMOUNT")


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int
    text: str = field(repr=False)


# 表格行会被拼成 "字段 | 值", 竖线也算分隔符
_SEPARATOR_CHAR = rf"(?:{SPACE}|[:：#.|｜])"
_LABEL_SEPARATOR = rf"{_SEPARATOR_CHAR}*"
_COLON = rf"{SPACE}*[:：|｜]{SPACE}*"
_LATIN_LEFT = r"(?<![A-Za-z])"
_CODE_LEFT = r"(?<![A-Za-z0-9])"
_CODE_RIGHT = r"(?![A-Za-z0-9])"
_NAME_WORD = r"[A-Za-z]+(?:[-'’][A-Za-z]+)*"

_USCC_ALPHABET = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_VALUES = {char: i for i, char in enumerate(_USCC_ALPHABET)}
_USCC_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)
_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)


def _luhn(text):
    digits = text.replace(" ", "").replace("-", "")
    total = sum(map(int, digits[-1::-2]))
    for char in digits[-2::-2]:
        doubled = int(char) * 2
        total += doubled - 9 if doubled > 9 else doubled
    return total % 10 == 0


def _uscc(text):
    total = sum(_USCC_VALUES[char] * weight for char, weight in zip(text, _USCC_WEIGHTS))
    return _USCC_VALUES[text[-1]] == -total % 31


def _idcard(text):
    total = sum(int(char) * weight for char, weight in zip(text, _ID_WEIGHTS))
    return text[-1].upper() == "10X98765432"[total % 11]


_SURNAMES = (
    "李王张刘陈杨黄赵吴周徐孙马朱胡郭何林罗高郑梁谢宋唐许韩冯邓曹彭曾萧田董潘袁蔡蒋余于杜叶程魏苏吕丁任卢沈钟姜崔谭陆范汪"
    "廖石金韦贾夏付方邹熊白孟秦邱侯江尹薛闫段雷龙黎史陶贺毛郝顾龚邵万覃武钱戴严欧莫孔向常汤康易乔赖文姚"
)
_INDUSTRY_EXCLUSIONS = (
    "秤|烟|表|琴|书|元件|元器件|产品|配件|器件|设备|标签|锁|钟|游戏|竞技|感|版|商务|手续|业务|许可|报关|退税|商品|货物|数据|额|件"
)
_COMPANY_LABELS = (
    r"卖方|买方|发货人|收货人|客户|供应商|Seller|Buyer|Shipper|Consignee|Exporter|Importer|Sold To|Bill To"
)
_DOC_CN_LABELS = r"提单号|运单号|订单号|合同号|发票号|报关单号|柜号|箱号"
_DOC_EN_LABELS = (
    rf"B/L|BL(?={SPACE}*No\b)|MAWB|HAWB|AWB|PO|P\.O\."
    rf"|(?:Order|Invoice|Contract|Container){SPACE}+No\b"
)
_DOC_SEPARATOR = rf"(?:{_SEPARATOR_CHAR}+|(?<=\.)|(?=[A-Za-z-]{{0,19}}[0-9])|(?=[A-Z-]{{5,20}}(?![A-Za-z0-9-])))"
_AMOUNT_LABELS = r"单价|总价|金额|货值|价值|总额|合计|预算|Unit Price|Price|Amount|Total|Value|Budget"

# 关键字模式用捕获组标出值。校验位只用于有相应约定的格式。
_RULES = (
    ("PHONE", r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d{4}){2}(?!\d)", None),
    ("PHONE", r"(?<!\d)0\d{2,3}-?\d{7,8}(?!\d)", None),
    ("PHONE", r"(?<!\d)\+[1-9]\d{0,2}(?:[ -]?\d){7,14}(?!\d)", None),
    ("EMAIL", r"(?<![A-Za-z0-9.!#$%&'*+/=?^_`{|}~-])"
     r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-][A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{0,63}@"
     r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}(?![A-Za-z0-9_-])", None),
    ("BANK", rf"{_CODE_LEFT}(?:[0-9]{{13,19}}|(?:[0-9]{{4}}[ -]){{3,4}}[0-9]{{1,4}}){_CODE_RIGHT}",
     lambda text: 13 <= sum(char.isdigit() for char in text) <= 19 and _luhn(text)),
    ("BANK", rf"{_LATIN_LEFT}(?i:银行账号|账号|账户|卡号|Account(?:{SPACE}+No\b)?|A/C|IBAN)"
     rf"(?![A-Za-z]){_LABEL_SEPARATOR}([A-Za-z0-9]{{8,34}}){_CODE_RIGHT}", None),
    ("BANK", rf"{_CODE_LEFT}[A-Z]{{2}}[0-9]{{2}}[A-Z0-9]{{11,30}}{_CODE_RIGHT}", None),
    ("USCC", rf"{_CODE_LEFT}[{_USCC_ALPHABET}]{{18}}{_CODE_RIGHT}", _uscc),
    ("IDCARD", rf"{_CODE_LEFT}[0-9]{{17}}[0-9Xx]{_CODE_RIGHT}", _idcard),
    ("TAXID", r"(?<!\d)[0-9]{2}-[0-9]{7}(?!\d)", None),
    ("TAXID", rf"{_LATIN_LEFT}(?i:VAT(?:{SPACE}+No\b)?|EORI|税号|纳税人识别号|Tax ID|TIN)"
     rf"(?![A-Za-z]){_LABEL_SEPARATOR}([A-Za-z0-9]{{8,20}}){_CODE_RIGHT}", None),
    ("COMPANY", rf"[{HAN}A-Za-z0-9()（）]{{2,30}}"
     r"(?:有限责任公司|股份有限公司|有限公司|集团|公司|工厂|厂|商行|贸易行)", None),
    ("COMPANY", rf"[{HAN}]{{2,8}}(?:电子|科技|贸易|实业|进出口|商贸|制造|工贸|电器)"
     rf"(?!{_INDUSTRY_EXCLUSIONS})", None),
    ("COMPANY", rf"(?<![A-Za-z0-9'’\-])(?:[A-Z][A-Za-z0-9]*(?:[-'’][A-Za-z0-9]+)*{SPACE}+){{1,6}}"
     rf"(?:Co\.,?{SPACE}*Ltd\.?|Limited|Ltd\.?|Inc\.?|LLC|L\.L\.C\.|GmbH|Corporation|Corp\.?|"
     rf"S\.A\.|S\.r\.l\.|B\.V\.|Pte\.?{SPACE}+Ltd\.?|PLC){_CODE_RIGHT}", None),
    ("COMPANY", rf"{_LATIN_LEFT}(?i:{_COMPANY_LABELS}){_COLON}([^{LINE_BREAKS},，;；]{{1,60}})", None),
    ("PERSON", rf"{_LATIN_LEFT}(?i:联系人|收件人|收货人|经办人|负责人|Attn|Attention|Contact(?:{SPACE}+Person)?)"
     rf"{_COLON}([{HAN}]{{2,4}}|{_NAME_WORD}(?:{SPACE}+{_NAME_WORD}){{0,3}})", None),
    ("PERSON", rf"[{_SURNAMES}][{HAN}]?(?:经理|先生|女士|小姐|老板|总监|主管|总)", None),
    ("DOCNO", rf"(?:(?:{_DOC_CN_LABELS}){_LABEL_SEPARATOR}|"
     rf"{_CODE_LEFT}(?i:{_DOC_EN_LABELS})(?i:{SPACE}*No(?={_SEPARATOR_CHAR}))?{_DOC_SEPARATOR})"
     r"([A-Za-z0-9-]{5,20})(?![A-Za-z0-9-])", None),
    ("DOCNO", rf"{_CODE_LEFT}[A-Z]{{4}}[0-9]{{7}}{_CODE_RIGHT}", None),
    ("ADDRESS", rf"{_LATIN_LEFT}(?i:收货地址|发货地址|地址|Address|Addr){_COLON}([^{LINE_BREAKS}]{{1,80}})", None),
    ("AMOUNT", rf"(?:{_LATIN_LEFT}(?i:US\$|USD|RMB|CNY|EUR)|[$¥￥€]){SPACE}*{NUMBER}[万kKwW]?", None),
    # 数字前面紧挨着 "大写字母_"（占位符 [AMOUNT_1] / ［AMOUNT_1］ 里的编号）不算金额
    ("AMOUNT", rf"{_LATIN_LEFT}(?i:{_AMOUNT_LABELS})(?![A-Za-z])[^\d{LINE_BREAKS}]{{0,8}}"
     rf"(?<![A-Z]_)({NUMBER}[万wW]?)", None),
)
_RULES = tuple((kind, re.compile(pattern), validate) for kind, pattern, validate in _RULES)
_AMOUNT_NUMBER = re.compile(rf"(?<![\d.]){NUMBER}[万wW]?")
_CURRENCY_SUFFIX = re.compile(rf"{SPACE}*(?:美元|美金|元|块|欧元|(?i:USD|RMB|CNY|EUR)(?![A-Za-z]))")
_PRIORITY = {kind: i for i, kind in enumerate(KINDS)}
_LEAD_FUNCTION_CHARS = "帮给替为向跟和与问找让请把从往"


def scan(text: str) -> list[Finding]:
    if not isinstance(text, str) or not text:
        return []

    candidates = []
    for kind, pattern, validate in _RULES:
        for match in pattern.finditer(text):
            start, end = match.span(pattern.groups)
            snippet = text[start:end].rstrip()
            if snippet and (validate is None or validate(snippet)):
                candidates.append(Finding(kind, start, start + len(snippet), snippet))

    # 先逐个读取数字再匹配币种，避免对无币种的长千分位数字反复回溯。
    for match in _AMOUNT_NUMBER.finditer(text):
        suffix = _CURRENCY_SUFFIX.match(text, match.end())
        if suffix:
            start, end = match.start(), suffix.end()
            candidates.append(Finding("AMOUNT", start, end, text[start:end]))

    # 行业词规则会把前面的"帮/给/找…"一起吞进公司名（"帮深圳华诚电子"）, 去掉这些虚词
    trimmed = []
    for hit in candidates:
        if hit.kind == "COMPANY":
            start = hit.start
            while hit.end - start > 4 and text[start] in _LEAD_FUNCTION_CHARS:
                start += 1
            if start != hit.start:
                hit = Finding("COMPANY", start, hit.end, text[start:hit.end])
        trimmed.append(hit)
    candidates = trimmed

    if not candidates:
        return []
    candidates.sort(key=lambda hit: (hit.start - hit.end, _PRIORITY[hit.kind], hit.start))
    occupied = bytearray(len(text))
    findings = []
    for hit in candidates:
        if occupied.find(b"\1", hit.start, hit.end) == -1:
            occupied[hit.start:hit.end] = b"\1" * (hit.end - hit.start)
            findings.append(hit)
    return sorted(findings, key=lambda hit: hit.start)
