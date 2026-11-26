"""
报关 agent：猜 HS 编码, 列出申报要填什么, 标一下被查的风险。

归类是报关里最容易出事的一步, 所以两条底线写死在这：
  1. 样例库没命中就直说没命中, 绝不编编码。
  2. 资质按目的地挑: 同一款耳机, 美国 FCC、欧盟 CE, 给错了等于没给。

税率也顺手吐出去, 成本引擎拿它算关税, 不再用一刀切的平均数。
税率是美国普通税率(demo 口径), 贸易战加征那种特殊情形不在里面。
"""
import json
import os

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "hs_samples.json")

DEST_MAP = {"欧盟": "欧盟", "欧洲": "欧盟", "德国": "欧盟", "法国": "欧盟"}


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def _certs_for(sample: dict, dest: str) -> list:
    certs = sample.get("certs", {})
    if isinstance(certs, list):  # 老格式兜底
        return certs
    key = DEST_MAP.get(dest, dest if dest in certs else "其他")
    return certs.get(key, certs.get("其他", []))


def precheck(profile: dict) -> dict:
    data = _load()
    cat = profile["category"]
    dest = profile["destination"]
    hit = None
    for s in data["samples"]:
        if cat in s["keyword"] or any(k in profile["raw"] for k in s["keyword"]):
            hit = s
            break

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
            "confidence": "中-高 (样例库精确匹配)",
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
        "confidence": "低",
    }
