"""
报关 agent：猜 HS 编码, 列出申报要填什么, 标一下被查的风险。

先给个能跑的版本, 学生接着改：
  1. 样例库现在才 4 类货, 再多补点
  2. 欧盟和美国要的资质不一样, 这个区别还没做
  3. 以后接真税则检索, 每条建议都得能追到出处

认不出来就老老实实说认不出来, 别瞎编编码。这个是底线。
"""
import json
import os

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "hs_samples.json")


def _load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def precheck(profile: dict) -> dict:
    data = _load()
    cat = profile["category"]
    hit = None
    for s in data["samples"]:
        if cat in s["keyword"] or any(k in profile["raw"] for k in s["keyword"]):
            hit = s
            break

    if hit:
        return {
            "hs_code": hit["hs_code"],
            "desc": hit["desc"],
            "decl_elements": hit["decl_elements"],
            "inspection_risk": hit["inspection_risk"],
            "risk_note": data["risk_note"].get(hit["inspection_risk"], ""),
            "certs": hit["certs"],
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
        "basis": f"{DATA} 无匹配条目 (诚实边界: 不编造编码)",
        "confidence": "低",
    }
