"""
报关 Agent (学生 B 负责完善, 这里是能跑的 baseline)
输入: 货物画像 dict
输出: HS 编码候选 + 申报要素 + 查验风险 + 依据

TODO(学生B):
  1. 扩大 hs_samples.json 覆盖面(目前只有4类)
  2. 加入目的地差异(欧盟/美国税率不同)
  3. 用 LLM + RAG 从真实税则检索, 每条建议附出处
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
