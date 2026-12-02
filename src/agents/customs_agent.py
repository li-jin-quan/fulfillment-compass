"""
报关 agent：HS 编码候选、申报要素、查验风险、资质、关税口径、四类单证齐套。

三条底线写死在这：
  1. 认不出来就直说认不出来, 绝不编编码。agent 模式下模型只能在这里给出的候选里选,
     选的编码由 agent 的复核再查一遍样例库。
  2. 资质按目的地挑: 同一款耳机, 美国 FCC、欧盟 CE, 给错了等于没给。
  3. 关税口径按目的地写清楚: 样例库只收了美国普通税率; 发别的地方明说"未收录, 按平均粗估",
     不拿美国税率冒充。中国原产输美的加征关税没算, 也要明说。

这个模块不调用任何外部模型（旧版会把原文发给模型做归类, 已去掉）。
"""
import json
import os
import re

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
DATA = os.path.join(_BASE, "data", "hs_samples.json")
DOCS_DATA = os.path.join(_BASE, "data", "customs_docs.json")

DEST_MAP = {"欧盟": "欧盟", "欧洲": "欧盟", "德国": "欧盟", "法国": "欧盟"}
DUTY_FALLBACK = 0.08
US_EXTRA_NOTE = "中国原产货物输美可能另有 301 等加征关税, 本卡未计入, 以美国海关当期规定为准"

FAIL_WORDS = ("拉取失败", "失败", "缺失", "没拉到", "不齐", "异常", "未入库")


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def doc_check(raw: str):
    """四类单证齐套性。只认输入里明说的失败, 没说就标待核实, 绝不编状态。"""
    with open(DOCS_DATA, encoding="utf-8") as f:
        defs = json.load(f)["docs"]
    raw = raw or ""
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


# 旧名字保留, 兼容外部调用
def _doc_check(profile: dict):
    return doc_check(profile.get("raw", ""))


def _certs_for(sample: dict, dest: str) -> list:
    certs = sample.get("certs", {})
    if isinstance(certs, list):  # 老格式兜底
        return certs
    key = DEST_MAP.get(dest, dest if dest in certs else "其他")
    return certs.get(key, certs.get("其他", []))


def duty_for(sample: dict | None, dest: str) -> dict:
    """关税口径: 返回 {rate, basis, note, known}。rate 一定有值（未收录时是粗估）。"""
    if sample and dest == "美国" and sample.get("duty_rate") is not None:
        r = float(sample["duty_rate"])
        return {"rate": r, "known": True,
                "basis": "HS %s 美国普通税率 %.1f%%" % (sample["hs_code"], r * 100),
                "note": US_EXTRA_NOTE}
    if sample:
        return {"rate": DUTY_FALLBACK, "known": False,
                "basis": "样例库未收录 %s 的 %s 进口税率, 按平均 %.0f%% 粗估" % (dest, sample["hs_code"], DUTY_FALLBACK * 100),
                "note": "以目的国海关税则为准"}
    return {"rate": DUTY_FALLBACK, "known": False,
            "basis": "HS 未归类, 按平均 %.0f%% 粗估" % (DUTY_FALLBACK * 100),
            "note": "没有编码就算不出税率"}


def candidates(profile: dict, k: int = 3) -> list:
    """归类候选: 先按品类精确命中, 再按原文关键词; 返回样例库条目（最多 k 条, 去重）。"""
    samples = _load()["samples"]
    cat = profile.get("category", "")
    text = " ".join(str(profile.get(x) or "") for x in ("product_name", "raw")).lower()
    out = []
    for s in samples:
        if cat and cat in s["keyword"]:
            out.append(s)
    for s in samples:
        if s in out:
            continue
        if cat in ("", "普货") and any(kw.lower() in text for kw in s["keyword"]):
            out.append(s)
    return out[:k]


def sample_by_code(code: str):
    for s in _load()["samples"]:
        if s["hs_code"] == code:
            return s
    return None


def build(sample: dict | None, profile: dict, classify_by: str, docs=None) -> dict:
    """把一条样例（或未命中）组装成报关预检结果。"""
    data = _load()
    dest = profile.get("destination", "美国")
    if docs is None:
        docs = doc_check(profile.get("raw", ""))
    docs_check, docs_risk = docs
    duty = duty_for(sample, dest)
    if sample:
        return {
            "hs_code": sample["hs_code"],
            "desc": sample["desc"],
            "decl_elements": sample["decl_elements"],
            "inspection_risk": sample["inspection_risk"],
            "risk_note": data["risk_note"].get(sample["inspection_risk"], ""),
            "certs": _certs_for(sample, dest),
            "duty_rate": duty["rate"],
            "duty_known": duty["known"],
            "duty_basis": duty["basis"],
            "duty_note": duty["note"],
            "basis": sample["basis"],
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
        "duty_rate": duty["rate"],
        "duty_known": False,
        "duty_basis": duty["basis"],
        "duty_note": duty["note"],
        "basis": "样例库无匹配条目 (诚实边界: 不编造编码)",
        "classify_by": classify_by,
        "confidence": "低",
        "docs_check": docs_check,
        "docs_risk": docs_risk,
    }


def precheck(profile: dict) -> dict:
    """本地规则归类: 候选第一名。"""
    cands = candidates(profile, k=1)
    return build(cands[0] if cands else None, profile, "样例库关键词匹配")
