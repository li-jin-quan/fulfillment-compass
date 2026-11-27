"""
报关 agent：猜 HS 编码, 列出申报要填什么, 标一下被查的风险。

归类是报关里最容易出事的一步, 三条底线写死在这：
  1. 认不出来就直说认不出来, 绝不编编码。LLM 给的答案也过校验:
     编码必须能在样例库里找到, 编不出来一样按"待人工归类"处理。
  2. 资质按目的地挑: 同一款耳机, 美国 FCC、欧盟 CE, 给错了等于没给。
  3. 税率用美国普通税率(demo 口径), 加征那些特殊情形明确说没算。

归类路径: LLM(拿样例库当候选, 让它选并给理由) -> 关键词匹配 -> 待人工。
前面挂了, 后面顶上, 永远有输出。
"""
import json
import os
import re

from .. import llm_client

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
DATA = os.path.join(_BASE, "data", "hs_samples.json")
DOCS_DATA = os.path.join(_BASE, "data", "customs_docs.json")

DEST_MAP = {"欧盟": "欧盟", "欧洲": "欧盟", "德国": "欧盟", "法国": "欧盟"}

FAIL_WORDS = ("拉取失败", "失败", "缺失", "没拉到", "不齐", "异常", "未入库")


def _doc_check(profile: dict):
    """四类单证齐套性。只认输入里明说的失败, 没说就标待核实, 绝不编状态。"""
    with open(DOCS_DATA, encoding="utf-8") as f:
        defs = json.load(f)["docs"]
    raw = profile.get("raw", "")
    rows, risks = [], []
    for d in defs:
        pat = re.escape(d["id"]) + r"[^\n，。；,;]{0,12}(" + "|".join(FAIL_WORDS) + ")"
        failed = bool(re.search(pat, raw))
        rows.append({
            "name": d["id"],
            "stage": d["stage"],
            "status": "拉取失败" if failed else "待核实",
            "why": d["why"],
            "on_fail": d["on_fail"],
        })
        if failed:
            risks.append(d["id"] + d["on_fail"])
    if risks:
        risk = "；".join(risks) + "。建议先补拉这几道单证再安排出运"
    else:
        risk = "四类单证需从关检系统拉取核实, 缺任何一道都会卡关"
    return rows, risk


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def _certs_for(sample: dict, dest: str) -> list:
    certs = sample.get("certs", {})
    if isinstance(certs, list):  # 老格式兜底
        return certs
    key = DEST_MAP.get(dest, dest if dest in certs else "其他")
    return certs.get(key, certs.get("其他", []))


def _classify_llm(profile: dict, samples: list):
    """让 LLM 在样例库候选里挑, 编码必须来自库里, 杜绝编造。失败返回 None。"""
    lib = "\n".join(
        f"- 编码 {s['hs_code']} | {s['desc']} | 关键词: {','.join(s['keyword'])}"
        for s in samples
    )
    prompt = f"""你是报关归类助手。根据货物描述, 从下面的税则候选里选最合适的编码。

候选(只能从这个列表里选, 没有合适的就回答"待人工归类"):
{lib}

货物描述: {profile['raw']}
解析出的品类: {profile['category']}

只输出 JSON:
{{"hs_code": "选中的编码或'待人工归类'", "reason": "一句话归类理由", "confidence": "高/中/低"}}"""
    ans = llm_client.chat_json([{"role": "user", "content": prompt}])
    if not ans:
        return None
    code = str(ans.get("hs_code", "")).strip()
    # 校验: 编码必须在库里。LLM 说得再好听, 编码是编的就退回人工。
    match = next((s for s in samples if s["hs_code"] == code), None)
    if match is None:
        return None
    return {"sample": match, "reason": ans.get("reason", ""), "confidence": ans.get("confidence", "中")}


def precheck(profile: dict) -> dict:
    data = _load()
    samples = data["samples"]
    cat = profile["category"]
    dest = profile["destination"]
    docs_check, docs_risk = _doc_check(profile)

    # 路径一: LLM 归类 (库里校验过编码, 不会编造)
    llm_hit = None
    if llm_client.enabled():
        llm_hit = _classify_llm(profile, samples)

    # 路径二: 关键词匹配 (LLM 没配或没认出来时兜底)
    if llm_hit:
        hit = llm_hit["sample"]
        classify_by = f"LLM ({llm_hit['confidence']}置信: {llm_hit['reason']})"
    else:
        hit = None
        for s in samples:
            if cat in s["keyword"] or any(k in profile["raw"] for k in s["keyword"]):
                hit = s
                break
        classify_by = "样例库关键词匹配"

    if hit:
        duty_rate = hit.get("duty_rate")
        return {
            "hs_code": hit["hs_code"],
            "desc": hit["desc"],
            "decl_elements": hit["decl_elements"],
            "inspection_risk": hit["inspection_risk"],
            "risk_note": data["risk_note"].get(hit["inspection_risk"], ""),
            "certs": _certs_for(hit, dest),
            "duty_rate": duty_rate,
            "duty_note": "美国普通税率, 加征等特殊情形未计入" if duty_rate is not None else "",
            "basis": hit["basis"],
            "classify_by": classify_by,
            "confidence": "中-高",
            "docs_check": docs_check,
            "docs_risk": docs_risk,
        }
    return {
        "hs_code": "待人工归类",
        "desc": "样例库未命中, 需专业报关行确认",
        "decl_elements": ["品名", "材质", "用途", "品牌", "规格"],
        "inspection_risk": "未知",
        "risk_note": "未命中样例库, 不做归类建议",
        "certs": [],
        "duty_rate": None,
        "duty_note": "没有编码就算不出税率, 关税按平均8%估算",
        "basis": "样例库无匹配条目 (诚实边界: 不编造编码)",
        "classify_by": classify_by,
        "confidence": "低",
        "docs_check": docs_check,
        "docs_risk": docs_risk,
    }
