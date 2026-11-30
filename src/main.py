"""
主入口：一句话进来, 一张决策卡出去。也支持直接导报关文件。

怎么跑：
  一句话:      python src/main.py "1000件蓝牙耳机 货值5万美元 200kg 发美国"
  导入文件:    python src/main.py --file 报关资料.xlsx   (也认 pdf / csv)
  开网页版:    pip install -r requirements.txt && uvicorn src.main:app --reload

  想用 LLM(归类更准、文件识别更全)就配三个环境变量:
    LLM_API_KEY / LLM_BASE_URL(默认 deepseek) / LLM_MODEL
  不配也能跑, 自动走规则兜底。

  网页版要先登录: admin / 现场演示密码。登录换 token, 前端带 token 调接口。
"""
import sys
import os
import time
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.agents import parser_agent, channel_agent, customs_agent, ops_agent, doc_agent
from src import cost_engine


def decide(text: str, profile: dict = None) -> dict:
    """核心编排: 输入一句话或一份文件画像, 输出一页决策卡。"""
    if profile is None:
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
    lines.append(f"   归类方式: {c2.get('classify_by', '样例库关键词匹配')}")
    lines.append(f"   申报要素: {', '.join(c2['decl_elements'])}")
    lines.append(f"   查验风险: {c2['inspection_risk']} — {c2['risk_note']}")
    lines.append(f"   所需资质(按{p['destination']}): {', '.join(c2['certs']) or '无'}")
    doc_line = ' ｜ '.join(f"{d['name']}:{d['status']}" for d in c2.get("docs_check", []))
    lines.append(f"   单证齐套: {doc_line}")
    lines.append(f"   {c2.get('docs_risk', '')}")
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
    ap = argparse.ArgumentParser(description="跨境履约参谋")
    ap.add_argument("text", nargs="*", help="一句话描述货物")
    ap.add_argument("--file", help="导入报关文件 (xlsx / pdf / csv)")
    args = ap.parse_args()

    if args.file:
        card = decide("", profile=doc_agent.import_file(args.file))
    else:
        text = " ".join(args.text) or "1000件蓝牙耳机 货值5万美元 200kg 发美国"
        card = decide(text)
    print(_fmt(card))
else:
    try:
        from fastapi import FastAPI, Request, Header, UploadFile
        from fastapi.responses import FileResponse, JSONResponse
        from src import guard, llm_client, store

        app = FastAPI(title="履约罗盘", description="跨境履约参谋")
        ROOT_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web")
        WEB = os.path.join(ROOT_WEB, "index.html")
        store.init_db()  # 启动即建表, 幂等

        def _gate(request, session):
            """登录 token + 限流。过不了就挡下来, 过得了返回 None。"""
            if not guard.session_ok(session):
                return JSONResponse({"detail": "先登录, 账号密码找现场工作人员要"}, status_code=401)
            ip = request.client.host if request.client else "unknown"
            ok, msg = guard.allow_request(ip)
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            return None

        @app.get("/")
        def index():
            """页面和接口同一个服务, 浏览器直接开这个地址就行。"""
            return FileResponse(WEB)

        @app.get("/stats")
        def stats_page():
            """运行看板页面。"""
            return FileResponse(os.path.join(ROOT_WEB, "stats.html"))

        @app.get("/captcha.js")
        def captcha_js():
            """两个页面共用的拼图交互, 放在服务端一起发。"""
            return FileResponse(os.path.join(ROOT_WEB, "captcha.js"),
                                media_type="application/javascript")

        @app.get("/api/config")
        def api_config():
            u = guard.usage()
            online = llm_client.enabled()
            return {
                "need_login": guard.need_login(),
                "need_captcha": guard.need_captcha(),
                "engine": "AI 在线" if online else "本地规则",
                "llm_online": online,
                "llm_used": u["llm_used"],
                "llm_limit": u["llm_limit"],
            }

        @app.get("/api/captcha")
        def api_captcha():
            """出一道拼图。缺口坐标只在服务端, 不返回给前端。"""
            return guard.captcha_new()

        @app.post("/api/captcha/verify")
        def api_captcha_verify(payload: dict):
            """拖动结束调这里。对了发一次性凭证, 题目不管对错都作废。"""
            voucher = guard.captcha_verify(payload.get("id"), payload.get("x"))
            if not voucher:
                return JSONResponse({"detail": "没对上, 再来一张"}, status_code=400)
            return {"voucher": voucher}

        @app.post("/api/login")
        def api_login(payload: dict, request: Request):
            """拼图解锁 + 账号密码换 token。登录也算一次请求, 顺手挡爆破。"""
            ip = request.client.host if request.client else "unknown"
            ok, msg = guard.allow_request(ip)
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            token = guard.login(payload.get("username"), payload.get("password"),
                                payload.get("captcha_token"))
            if not token:
                return JSONResponse({"detail": "先拖开拼图, 账号密码也要对"}, status_code=401)
            return {"token": token, "expires_in": guard.SESSION_TTL}

        @app.post("/api/decide")
        def api_decide(payload: dict, request: Request, x_session: str = Header(default="")):
            blocked = _gate(request, x_session)
            if blocked:
                return blocked
            text = (payload.get("text") or "").strip()
            if not text:
                return JSONResponse({"detail": "先把货描述一下"}, status_code=400)
            if len(text) > guard.MAX_TEXT:
                return JSONResponse({"detail": "描述太长了, 压到 2000 字以内"}, status_code=400)
            t0 = time.time()
            card = decide(text)
            store.record({"text": text}, card, int((time.time() - t0) * 1000), source="text")
            return card

        @app.post("/api/decide-file")
        async def api_decide_file(f: UploadFile, request: Request, x_session: str = Header(default="")):
            """报关文件直接丢进来, 存临时文件走同一套导入。"""
            blocked = _gate(request, x_session)
            if blocked:
                return blocked
            f.file.seek(0, 2)
            size = f.file.tell()
            f.file.seek(0)
            if size > guard.MAX_FILE:
                return JSONResponse({"detail": "文件太大了, 最多 8MB"}, status_code=400)
            import tempfile, shutil
            suffix = os.path.splitext(f.filename or "")[1].lower()
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
            shutil.copyfileobj(f.file, tmp)
            tmp.close()
            try:
                t0 = time.time()
                profile = doc_agent.import_file(tmp.name)
                card = decide("", profile=profile)
                store.record({"file": f.filename or "upload"}, card,
                             int((time.time() - t0) * 1000), source="file")
                return card
            finally:
                os.unlink(tmp.name)

        @app.get("/api/stats")
        def api_stats(request: Request, x_session: str = Header(default="")):
            """运行看板：调用量 / 成功率 / 引擎占比 / 最近记录。要登录。"""
            blocked = _gate(request, x_session)
            if blocked:
                return blocked
            s = store.stats()
            s["usage"] = guard.usage()
            return s

        @app.get("/api/health")
        def health():
            return {"status": "ok", "service": "fulfillment-compass",
                    "decisions": store.stats()["total"]}
    except ImportError:
        app = None  # fastapi 未安装时只保留 CLI
