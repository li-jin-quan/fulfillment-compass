"""
主入口：一句话进来, 一张决策卡出去。

怎么跑：
  不想装东西：python src/main.py "1000件蓝牙耳机 货值5万美元 200kg 发美国"
  想开网页版：先 pip install -r requirements.txt
             再 uvicorn src.main:app --reload
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.agents import parser_agent, channel_agent, customs_agent, ops_agent
from src import cost_engine


def decide(text: str) -> dict:
    """核心编排: 输入一句话, 输出一页决策卡。"""
    profile = parser_agent.parse(text)
    channels = channel_agent.recommend(profile)
    customs = customs_agent.precheck(profile)
    ops = ops_agent.advise(profile)
    cost = cost_engine.build(profile, channels, customs, ops)

    return {
        "货物画像": profile,
        "决策卡": {
            "①渠道选型": channels,
            "②报关预检": customs,
            "③到岸成本穿透": cost,
            "④海外仓补货": ops["restock"],
            "⑤结汇窗口": ops["fx"],
        },
        "诚实边界": "辅助决策建议, 不替代报关行, 不出具法律效力报关单, 不承诺税率结果",
    }


def _fmt(card: dict) -> str:
    lines = []
    p = card["货物画像"]
    d = card["决策卡"]
    lines.append("=" * 60)
    lines.append("跨境履约参谋 · 一页决策卡")
    lines.append("=" * 60)
    lines.append(f"货物: {p['quantity']}件 {p['category']} | 货值 ${p['value_usd']:,.0f} | {p['weight_kg']}kg | 发{p['destination']}")
    tags = []
    if p.get("has_battery"):
        tags.append("带电")
    if p.get("urgent"):
        tags.append("加急")
    if tags:
        lines.append(f"  标记: {' / '.join(tags)}")
    if p["inferred_fields"]:
        lines.append(f"  ⚠ 未识别字段(用了默认值): {', '.join(p['inferred_fields'])}")
    lines.append("")
    lines.append("① 渠道选型 (成本/时效/稳定性)")
    for i, c in enumerate(d["①渠道选型"], 1):
        lines.append(f"   {i}. {c['id']}  ${c['cost_usd']}  {c['days']}天  稳定{c['reliability']}  得分{c['score']}")
        lines.append(f"      → {c['why']}")
    c2 = d["②报关预检"]
    lines.append("")
    lines.append("② 报关预检")
    lines.append(f"   HS编码: {c2['hs_code']}  ({c2['desc']})")
    lines.append(f"   申报要素: {', '.join(c2['decl_elements'])}")
    lines.append(f"   查验风险: {c2['inspection_risk']} — {c2['risk_note']}")
    lines.append(f"   所需资质(按{p['destination']}): {', '.join(c2['certs']) or '无'}")
    lines.append(f"   依据: {c2['basis']}")
    c3 = d["③到岸成本穿透"]
    lines.append("")
    lines.append("③ 到岸成本穿透")
    for k, v in c3["items"].items():
        lines.append(f"   {k}: ${v:,.2f}")
    lines.append(f"   合计: ${c3['total_usd']:,.2f} (货值的 {c3['total_pct_of_value']}%)")
    lines.append(f"   关税口径: {c3['duty_basis']}")
    lines.append(f"   ★ {c3['insight']}")
    for w in c3.get("warnings", []):
        lines.append(f"  ⚠ {w}")
    lines.append("")
    lines.append("④ 海外仓补货")
    rs = d["④海外仓补货"]
    lines.append(f"   建议备货 {rs['suggest_qty']} 件 | {rs['split']}")
    lines.append(f"   算法: {rs['logic']}")
    fx = d["⑤结汇窗口"]
    lines.append("⑤ 结汇窗口")
    lines.append(f"   汇率 ${fx['base_rate']} | 建议 {fx['best_window']} @ {fx['best_rate']}")
    lines.append("")
    lines.append("—" * 30)
    lines.append(card["诚实边界"])
    return "\n".join(lines)


if __name__ == "__main__":
    text = " ".join(sys.argv[1:]) or "1000件蓝牙耳机 货值5万美元 200kg 发美国"
    print(_fmt(decide(text)))
else:
    try:
        from fastapi import FastAPI
        app = FastAPI(title="Fulfillment Compass", description="跨境履约参谋")

        @app.post("/api/decide")
        def api_decide(payload: dict):
            return decide(payload.get("text", ""))

        @app.get("/")
        def health():
            return {"status": "ok", "service": "fulfillment-compass"}
    except ImportError:
        app = None  # fastapi 未安装时只保留 CLI
