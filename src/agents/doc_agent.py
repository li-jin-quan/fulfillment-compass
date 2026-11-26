"""
文档导入 agent: 报关资料(Excel/PDF/CSV)直接丢进来, 解析成订单数据。

报关员日常的真实工作流: 客户甩来一份发票、装箱单或采购清单,
人工把它抄成报关单数据。这个 agent 干的就是把抄的活省掉。

支持三种文件:
  .xlsx  用 openpyxl 读(没装这个包就明确报错提示)
  .pdf   用 pdfplumber 抽文字和表格(同样没装就提示)
  .csv   标准库直接读, 零依赖

解析策略:
  有 LLM -> 整表内容丢给 LLM, 按提示词抽成结构化订单, 什么歪表都能认
  没 LLM -> 只做表头关键词映射, 认不出的字段老实标出来, 不瞎填
"""
import csv
import json
import os

from . import parser_agent
from .. import llm_client

# 常见表头叫法 -> 订单字段。没 LLM 时靠它兜底, 覆盖八成常见格式。
HEADER_MAP = {
    "品名": "product_name", "产品名称": "product_name", "货物品名": "product_name",
    "product": "product_name", "description": "product_name", "item": "product_name",
    "数量": "quantity", "qty": "quantity", "件数": "quantity",
    "总金额": "value_usd", "总价": "value_usd", "金额": "value_usd",
    "amount": "value_usd", "total": "value_usd", "value": "value_usd",
    "毛重": "weight_kg", "重量": "weight_kg", "净重": "weight_kg",
    "weight": "weight_kg", "gross": "weight_kg",
    "目的国": "destination", "目的地": "destination", "国家": "destination",
    "country": "destination", "destination": "destination",
    "币种": "currency", "currency": "currency",
    "单价": "unit_price", "price": "unit_price",
}


def _read_xlsx(path: str):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise SystemExit("读 xlsx 需要 openpyxl: pip install openpyxl")
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    return [list(r) for r in ws.iter_rows(values_only=True)]


def _read_pdf(path: str):
    try:
        import pdfplumber
    except ImportError:
        raise SystemExit("读 pdf 需要 pdfplumber: pip install pdfplumber")
    chunks = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            t = page.extract_text() or ""
            if t.strip():
                chunks.append(t)
            for tbl in page.extract_tables():
                for row in tbl:
                    chunks.append(" | ".join(str(c) for c in row if c is not None))
    return chunks


def _read_csv(path: str):
    rows = []
    # 报关文件常见 GBK 编码, utf-8 失败就换
    for enc in ("utf-8-sig", "gbk"):
        try:
            with open(path, encoding=enc) as f:
                rows = [r for r in csv.reader(f) if any(x.strip() for x in r)]
            break
        except UnicodeDecodeError:
            continue
    return rows


def _rows_to_text(rows) -> str:
    out = []
    for r in rows:
        cells = [str(c).strip() for c in r if c is not None and str(c).strip() != ""]
        if cells:
            out.append(" | ".join(cells))
    return "\n".join(out[:80])  # 防止超大表撑爆提示词, 前 80 行够了


def _extract_by_llm(text: str) -> dict:
    prompt = f"""下面是一份报关相关文件(发票/装箱单/采购清单)的内容。把它整理成报关订单的 JSON, 只输出 JSON:
{{
  "product_name": "品名",
  "category": "品类, 用一个词, 比如 耳机/服装/玩具/家具/鞋靴/化妆品/灯具/手机配件/锂电池/充电器/杯子/普货",
  "quantity": 数量(整数),
  "value_usd": 总货值(美元数字, 不是美元就按币种估算换算),
  "weight_kg": 重量kg(数字),
  "destination": "目的国/地区, 比如 美国/欧盟/德国/日本/东南亚",
  "currency": "文件里的币种",
  "unfound": ["文件里没有的字段"]
}}
文件内容:
{text[:6000]}"""
    return llm_client.chat_json([{"role": "user", "content": prompt}])


def _coerce(field: str, raw: str):
    """数字字段转类型, 转不动返回 None。"""
    raw = str(raw).strip().replace(",", "").replace("$", "").replace("¥", "")
    if field in ("quantity", "value_usd", "weight_kg"):
        try:
            n = float(raw)
            return int(n) if field == "quantity" else n
        except ValueError:
            return None
    return raw or None


def _extract_by_headers(rows) -> dict:
    """没 LLM 的兜底。真实发票长这样: 前几行公司抬头, 中间才是表头,
    重量目的国还喜欢竖着写(毛重 | 260)。两种结构都认。"""
    out = {}

    # 找表头行: 命中已知关键词最多的那一行才算表头
    best_idx, best_hits = -1, 0
    for i, r in enumerate(rows):
        hits = sum(
            1 for c in r for k in HEADER_MAP
            if k.lower() in str(c).strip().lower()
        )
        if hits > best_hits:
            best_idx, best_hits = i, hits

    if best_hits >= 2 and best_idx + 1 < len(rows):
        header = [str(c).strip().lower() for c in rows[best_idx]]
        col_of = {}
        for idx, h in enumerate(header):
            for k, field in HEADER_MAP.items():
                if k.lower() in h and field not in col_of:
                    col_of[field] = idx
        body = rows[best_idx + 1]
        for field, idx in col_of.items():
            if idx < len(body):
                v = _coerce(field, body[idx])
                if v is not None:
                    out[field] = v

    # 纵向键值对兜底: "毛重 | 260"、"目的国 | 美国" 这种, 表格里很常见
    for r in rows:
        for j in range(len(r) - 1):
            cell = str(r[j]).strip().lower()
            for k, field in HEADER_MAP.items():
                if k.lower() in cell and field not in out:
                    v = _coerce(field, r[j + 1])
                    if v is not None:
                        out[field] = v
    return out


def import_file(path: str) -> dict:
    """主入口: 文件路径 -> 订单画像 (和 parser_agent.parse 的输出同一套字段)。"""
    if not os.path.isfile(path):
        raise SystemExit(f"文件不存在: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xlsx":
        rows = _read_xlsx(path)
    elif ext == ".pdf":
        rows = _read_pdf(path)
    elif ext == ".csv":
        rows = _read_csv(path)
    else:
        raise SystemExit("只认 xlsx / pdf / csv, 其他格式转成这三种再来")

    text = _rows_to_text(rows)
    order = _extract_by_llm(text) if llm_client.enabled() else _extract_by_headers(rows)

    if not order or not order.get("product_name"):
        raise SystemExit(
            "文件里的关键字段(品名)没认出来。配了 LLM_API_KEY 可以大幅提升识别率,\n"
            "或者把品名/数量/货值/重量/目的国补进文件表头里再试。"
        )

    # 拼一句话走统一解析入口, 品类/带电这些衍生判断复用现成逻辑
    summary = (
        f"{order.get('quantity', '')}{order.get('product_name', '')} "
        f"货值{order.get('value_usd', '')}美元 {order.get('weight_kg', '')}kg "
        f"发{order.get('destination', '美国')}"
    )
    profile = parser_agent.parse(summary)
    # 文件里明确解析出来的字段直接覆盖, 不靠一句话再猜一遍
    for k in ("quantity", "value_usd", "weight_kg", "destination", "product_name"):
        if order.get(k):
            profile[k] = order[k]
    profile["raw"] = f"文件导入: {os.path.basename(path)}\n" + text[:500]
    profile["source_file"] = os.path.basename(path)
    profile["extract_by"] = "llm" if llm_client.enabled() else "表头关键词"
    profile["order_detail"] = order
    return profile
