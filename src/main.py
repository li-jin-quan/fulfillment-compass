"""
主入口：一句话进来, 一张决策卡出去。也支持直接导报关文件。

怎么跑：
  一句话:      python src/main.py "1000件蓝牙耳机 货值5万美元 200kg 发美国"
  导入文件:    python src/main.py --file 报关资料.xlsx   (也认 pdf / csv)
  开网页版:    pip install -r requirements.txt && uvicorn src.main:app --reload

  想用 LLM(归类更准、文件识别更全)就配三个环境变量:
    LLM_API_KEY / LLM_BASE_URL(默认 deepseek) / LLM_MODEL
  不配也能跑, 自动走规则兜底。

  网页版要先登录: admin / 现场演示密码。登录换服务端会话 token。
  生产环境启动前必须配 ADMIN_PASSWORD_HASH 和 SESSION_SECRET, 否则拒绝启动。
  生成密码哈希: python -m src.config --hash "你的密码"
"""
import sys
import os
import time
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.agents import parser_agent, channel_agent, customs_agent, ops_agent, doc_agent
from src import cost_engine


def decide(text: str, profile: dict = None) -> dict:
    """本地规则流水线: 输入一句话或一份文件画像, 输出一页决策卡。不调用任何外部模型。
    agent 模式（会追问、会重规划、带出站审计）见 src/agent/。"""
    if profile is None:
        profile = parser_agent.parse(text)
    feasible = channel_agent.feasible(profile)
    channels = feasible[:3]
    chosen = channels[0] if channels else None
    customs = customs_agent.precheck(profile)
    ops = ops_agent.advise(profile, chosen, feasible)
    cost = cost_engine.build(profile, channels, customs, ops, chosen=chosen, feasible=feasible)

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
    from src import config as _cfgmod  # 配置校验要在 try 外, 否则 except 引用不到

    try:
        import uuid
        from fastapi import FastAPI, Request, Header, UploadFile
        from fastapi.responses import FileResponse, JSONResponse, Response
        from src import audit, config, guard, llm_client, session, store

        CFG = config.Config()

        app = FastAPI(title="履约罗盘", description="跨境履约参谋")
        ROOT_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "web")
        WEB = os.path.join(ROOT_WEB, "index.html")
        store.init_db()
        session.init_db()
        session.cleanup()

        @app.middleware("http")
        async def security_headers(request: Request, call_next):
            """每个响应都带安全头 + 请求 ID, 排查时按 ID 捞审计日志。"""
            rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
            request.state.request_id = rid
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
            csp = ("default-src 'self'; img-src 'self' data:; "
                   "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                   "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'")
            response.headers["Content-Security-Policy"] = csp
            if CFG.production:
                response.headers["Strict-Transport-Security"] = (
                    "max-age=31536000; includeSubDomains")
                response.headers["Cache-Control"] = "no-store"
            return response

        def client_ip(request: Request) -> str:
            # 不信任 X-Forwarded-For, 除非明确知道前面有自己配的反代。
            # 单机路演和 docker 直连都拿 client.host 就行。
            return request.client.host if request.client else "unknown"

        def _gate(request, token):
            """会话 + 限流。过不了挡下来, 过得了返回 None。"""
            if not guard.session_ok(token):
                audit.log("auth_denied", result="denied", ip=client_ip(request),
                          path=request.url.path, request_id=request.state.request_id)
                return JSONResponse({"detail": "先登录, 账号密码找现场工作人员要"}, status_code=401)
            ok, msg = guard.allow_request(client_ip(request))
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            return None

        @app.get("/")
        def index():
            return FileResponse(WEB)

        @app.get("/stats")
        def stats_page():
            return FileResponse(os.path.join(ROOT_WEB, "stats.html"))

        @app.get("/captcha.js")
        def captcha_js():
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
        def api_captcha(request: Request):
            ip = client_ip(request)
            if not guard.captcha_allowed(ip):
                audit.log("captcha", result="denied", ip=ip, reason="too_many")
                return JSONResponse({"detail": "出题太快了, 歇几秒"}, status_code=429)
            return guard.captcha_new(ip)

        @app.post("/api/captcha/verify")
        def api_captcha_verify(payload: dict, request: Request):
            voucher, err = guard.captcha_verify(
                payload.get("id"), payload.get("x"), client_ip(request))
            if not voucher:
                return JSONResponse({"detail": err}, status_code=400)
            return {"voucher": voucher, "expires_in": CFG.captcha_ttl}

        @app.post("/api/login")
        def api_login(payload: dict, request: Request):
            ip = client_ip(request)
            ok, msg = guard.allow_request(ip)
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            token, err = guard.login(
                payload.get("username"), payload.get("password"),
                payload.get("captcha_token"), ip)
            if not token:
                return JSONResponse({"detail": err}, status_code=401)
            return {"token": token, "expires_in": guard.SESSION_TTL}

        @app.post("/api/logout")
        def api_logout(request: Request, x_session: str = Header(default="")):
            ip = client_ip(request)
            ok = guard.logout(x_session, ip)
            if not ok:
                return JSONResponse({"detail": "会话已经失效了"}, status_code=401)
            return {"status": "ok"}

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
            audit.log("decision", result="ok", ip=client_ip(request), source="text",
                      request_id=request.state.request_id)
            return card

        @app.post("/api/decide-file")
        async def api_decide_file(f: UploadFile, request: Request, x_session: str = Header(default="")):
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
                audit.log("decision", result="ok", ip=client_ip(request), source="file",
                          request_id=request.state.request_id)
                return card
            finally:
                os.unlink(tmp.name)

        @app.get("/api/stats")
        def api_stats(request: Request, x_session: str = Header(default="")):
            blocked = _gate(request, x_session)
            if blocked:
                return blocked
            s = store.stats()
            s["usage"] = guard.usage()
            return s

        @app.get("/probe.png")
        def probe_png():
            """1x1 透明图, 专给本地双击 HTML 时探活用 (img 标签不受 CORS 拦)。"""
            import base64
            png = base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
            return Response(content=png, media_type="image/png")

        @app.get("/api/health")
        def health():
            return {"status": "ok", "service": "fulfillment-compass",
                    "env": CFG.env,
                    "decisions": store.stats()["total"]}

        @app.get("/api/audit")
        def api_audit(request: Request, x_session: str = Header(default=""), n: int = 20):
            """最近 n 条安全审计。只有登录后能看。"""
            blocked = _gate(request, x_session)
            if blocked:
                return blocked
            return {"events": audit.tail(min(max(n, 1), 200))}
    except _cfgmod.ConfigError as e:
        app = None
        print(f"[配置错误] {e}", file=sys.stderr)
    except ImportError:
        app = None  # fastapi 未安装时只保留 CLI
