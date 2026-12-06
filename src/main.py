"""
主入口：一句话或一份报关资料进来, 一张决策卡出去。

怎么跑：
  网页版:      pip install -r requirements.txt && uvicorn src.main:app
  agent 命令行: python src/main.py --agent "1000件蓝牙耳机 货值5万美元 加急 发美国"   （会追问, 会重规划）
  本地流水线:  python src/main.py "1000件蓝牙耳机 货值5万美元 200kg 发美国"          （零依赖, 断网可跑）
  导入文件:    python src/main.py --file 报关资料.xlsx [--agent]

  想让模型来规划就配 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL（OpenAI 兼容、支持函数调用）;
  想要知乎社区情报就配 ZHIHU_ACCESS_SECRET。都不配也能跑, 自动走本地规划。

  网页版要先登录。账号与角色见 src/config.py 的 USERS_JSON 说明。
  生产环境启动前必须配 ADMIN_PASSWORD_HASH 和 SESSION_SECRET, 否则拒绝启动。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.agents import parser_agent, channel_agent, customs_agent, ops_agent, doc_agent
from src import cost_engine


def decide(text: str, profile: dict = None) -> dict:
    """本地规则流水线: 输入一句话或一份文件画像, 输出一页决策卡。不调用任何外部模型。
    agent 模式（会追问、会重规划、带出站审计）见 src/agent/。"""
    if profile is None:
        profile = parser_agent.parse(text)
    # 私有规则（停收、调价、加时效）对兼容接口同样生效; 这里只用公开渠道, 输出格式不变
    from src.knowledge import private_store
    usable, _, _ = private_store.snapshot().apply_channels(profile)
    public = [c for c in usable if not c.get("private_channel")]
    pool, notes = channel_agent.eligible(profile, channels=public)
    feasible = channel_agent.score(profile, pool, None, notes)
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
    lines.append("跨境履约参谋 · 一页决策卡（本地流水线）")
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
    for n in c3.get("notes", []):
        lines.append(f"  · {n}")
    lines.append("")
    lines.append("④ 海外仓补货")
    rs = d["④海外仓补货"]
    lines.append(f"   海外仓目标库存(含在途) {rs['suggest_qty']} 件 | {rs['split']}")
    lines.append(f"   算法: {rs['logic']}")
    fx = d["⑤结汇窗口"]
    lines.append("⑤ 结汇窗口")
    lines.append(f"   汇率 ${fx['base_rate']} | 建议 {fx['best_window']} @ {fx['best_rate']}")
    lines.append("")
    lines.append("—" * 30)
    lines.append(card["诚实边界"])
    return "\n".join(lines)


def _cli_agent(text: str = "", file_path: str = "", role: str = "internal"):
    """命令行里跑 agent: 追问时在终端里回答。"""
    from src.agent import runner
    from src.knowledge import private_store
    from src.privacy import egress
    kb = private_store.snapshot()
    gate = egress.EgressGate(secrets=kb.secret_strings(), numeric_secrets=kb.secret_numbers())
    if file_path:
        profile = doc_agent.import_file(file_path, gate=gate)
        ctx = runner.new_context(profile, "cli", role, source="file", file_text=profile.get("raw", ""),
                                 file_name=os.path.basename(file_path), kb=kb, gate=gate)
    else:
        ctx = runner.new_context(parser_agent.parse(text), "cli", role, original_text=text, kb=kb, gate=gate)
    events = runner.drive(ctx)
    while True:
        for ev in events:
            _print_event(ev)
        if not ctx.pending:
            break
        ans = input(f"  ? {ctx.pending['question']} {ctx.pending['options']} > ").strip()
        events = runner.resume(ctx, ans)


def _print_event(ev: dict):
    t = ev["type"]
    if t == "start":
        print(f"[开始] 引擎={'模型规划 ' + ev['model'] if ev['engine'] == 'llm' else '本地规划'}  知识库 {ev['kb_version']}")
        if ev.get("redactions"):
            print(f"  出站前脱敏: {ev['redactions']}")
        if ev.get("injection"):
            print(f"  ⚠ 疑似注入, 已按数据处理: {ev['injection']}")
    elif t == "thought":
        print(f"  💭 {ev['text']}")
    elif t == "tool_result":
        print(f"  [{ev['step']}] {ev['tool']}: {ev['label']}")
    elif t == "replan":
        print(f"  ↻ {ev['reason']}")
    elif t == "fallback":
        print(f"  ⇢ 切到本地规划: {ev['reason']}")
    elif t == "egress":
        print(f"  ⇡ 出站 {ev['dest']} {ev['bytes']}B 脱敏{ev['findings']}{' 已拦截' if ev['blocked'] else ''}")
    elif t == "final":
        c = ev["card"]
        d = c.get("decision") or {}
        print("=" * 60)
        if c.get("failed"):
            print("没有形成方案:", c["failed"])
            return
        ch = d["channel"]
        print(f"方案: {ch['name']} ｜ {ch['days']} 天 ｜ 运费 ${ch['price_usd']:,.0f}")
        if d.get("split"):
            sp = d["split"]
            print(f"  分批: {int(sp['fast_share'] * 100)}% 走 {sp['fast']} + 其余走 {sp['slow']}")
        print(f"HS: {c['customs']['hs_code']} ｜ 资质: {'、'.join(c['customs']['certs'])}")
        print(f"到岸成本: ${c['cost']['total_usd']:,.0f}（货值的 {c['cost']['total_pct_of_value']}%）")
        for r in d.get("reasons", []):
            print("  理由:", r)
        for r in d.get("risks", []):
            print("  风险:", r)
        if c.get("internal", {}).get("plan"):
            pl = c["internal"]["plan"]
            print(f"  [内部] 毛利 ${pl['gross_margin_usd']:,.0f}（{pl['margin_pct']}%）")
        s = c["privacy"]["summary"]
        print(f"隐私: 出站 {s['calls']} 次 / {s['bytes']} 字节, 拦截 {s['blocked']} 次")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="跨境履约参谋")
    ap.add_argument("text", nargs="*", help="一句话描述货物")
    ap.add_argument("--file", help="导入报关文件 (xlsx / pdf / csv / txt / 图片)")
    ap.add_argument("--agent", action="store_true", help="用 agent 模式（会追问、会重规划、带出站审计）")
    ap.add_argument("--role", default="internal", choices=["internal", "customer"], help="agent 模式的视角")
    args = ap.parse_args()

    text = " ".join(args.text) or ("" if args.file else "1000件蓝牙耳机 货值5万美元 200kg 发美国")
    if args.agent:
        _cli_agent(text, args.file or "", args.role)
    elif args.file:
        print(_fmt(decide("", profile=doc_agent.import_file(args.file))))
    else:
        print(_fmt(decide(text)))
else:
    from src import config as _cfgmod  # 配置校验要在 try 外, 否则 except 引用不到

    try:
        import uuid
        from fastapi import FastAPI, Request, Header, UploadFile
        from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
        from src import audit, config, guard, llm_client, session, store
        from src.agent import render as agent_render
        from src.agent import runner as agent_runner
        from src.agent import community as agent_community
        from src.knowledge import private_store
        from src.privacy import egress as egress_mod

        CFG = config.Config()

        app = FastAPI(title="履约罗盘", description="跨境履约参谋")
        ROOT_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
        WEB = os.path.join(ROOT_WEB, "index.html")
        store.init_db()
        session.init_db()
        session.cleanup()

        @app.middleware("http")
        async def security_headers(request: Request, call_next):
            """每个响应都带安全头 + 请求 ID, 排查时按 ID 捞审计日志。"""
            rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
            rid = "".join(ch for ch in rid if ch.isalnum() or ch in "-_")[:40] or uuid.uuid4().hex[:16]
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
                response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                response.headers["Cache-Control"] = "no-store"
            return response

        def client_ip(request: Request) -> str:
            # 默认不信任转发头。TRUST_PROXY=1 时（前面是自己配的 nginx, 它会覆盖写 X-Real-IP）
            # 才用 X-Real-IP, 否则所有人共用反代的 IP, 限流和拼图凭证都会串。
            if CFG.trust_proxy:
                real = (request.headers.get("x-real-ip") or "").strip()
                if real and len(real) <= 45 and all(ch in "0123456789abcdefABCDEF.:" for ch in real):
                    return real
            return request.client.host if request.client else "unknown"

        def _gate(request, token, role: str = None, rate: bool = True):
            """会话 + 角色 + 限流。返回 (挡下的响应或 None, 会话信息)。"""
            info = guard.session_info(token)
            if info is None:
                audit.log("auth_denied", result="denied", ip=client_ip(request),
                          path=request.url.path, request_id=request.state.request_id)
                return JSONResponse({"detail": "先登录, 账号密码找现场工作人员要"}, status_code=401), None
            if role and info.get("role") != role:
                audit.log("auth_denied", result="denied", ip=client_ip(request), user=info["user"],
                          path=request.url.path, reason="role", request_id=request.state.request_id)
                return JSONResponse({"detail": "这个功能只对内部账号开放"}, status_code=403), None
            if rate:
                ok, msg = guard.allow_request(client_ip(request))
                if not ok:
                    return JSONResponse({"detail": msg}, status_code=429), None
            return None, info

        @app.get("/")
        def index():
            return FileResponse(WEB)

        @app.get("/stats")
        def stats_page():
            return FileResponse(os.path.join(ROOT_WEB, "stats.html"))

        @app.get("/favicon.ico", include_in_schema=False)
        def favicon():
            return FileResponse(os.path.join(ROOT_WEB, "favicon.ico"), media_type="image/vnd.microsoft.icon")

        @app.get("/captcha.js")
        def captcha_js():
            return FileResponse(os.path.join(ROOT_WEB, "captcha.js"), media_type="application/javascript")

        SAMPLES = {"test_invoice.csv": "text/csv", "test_invoice.pdf": "application/pdf",
                   "test_invoice.png": "image/png", "test_invoice.txt": "text/plain; charset=utf-8",
                   "test_invoice.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}

        @app.get("/samples/{name}")
        def sample_file(name: str):
            """示例发票（合成数据）, 方便评委试导入。只认白名单里的文件名。"""
            if name not in SAMPLES:
                return JSONResponse({"detail": "没有这个示例"}, status_code=404)
            path = os.path.join(os.path.dirname(ROOT_WEB), "data", name)
            return FileResponse(path, media_type=SAMPLES[name], filename=name)

        @app.get("/api/config")
        def api_config():
            u = guard.usage()
            online = llm_client.enabled()
            from src.agent import tools as agent_tools
            from src.agents import doc_agent as _doc
            return {
                "need_login": guard.need_login(),
                "need_captcha": guard.need_captcha(),
                "demo_open": CFG.demo_open,
                "engine": "AI 在线" if online else "本地规划",
                "llm_online": online,
                "llm_model": llm_client.model_name() if online else "",
                "llm_used": u["llm_used"],
                "llm_limit": u["llm_limit"],
                "zhihu_online": agent_tools.zhihu_client().enabled(),
                "ocr": _doc.ocr_available(),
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
            voucher, err = guard.captcha_verify(payload.get("id"), payload.get("x"), client_ip(request))
            if not voucher:
                return JSONResponse({"detail": err}, status_code=400)
            return {"voucher": voucher, "expires_in": CFG.captcha_ttl}

        @app.post("/api/login")
        def api_login(payload: dict, request: Request):
            ip = client_ip(request)
            ok, msg = guard.allow_request(ip)
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            token, err = guard.login(payload.get("username"), payload.get("password"),
                                     payload.get("captcha_token"), ip)
            if not token:
                return JSONResponse({"detail": err}, status_code=401)
            info = guard.session_info(token) or {}
            return {"token": token, "expires_in": guard.SESSION_TTL,
                    "user": info.get("user"), "role": info.get("role"), "tier": info.get("tier")}

        @app.post("/api/demo-login")
        def api_demo_login(request: Request):
            """评委演示入口: 免账号、免拼图, 只发客户视角会话。DEMO_OPEN 一关就自动失效。"""
            token, err = guard.demo_login(client_ip(request))
            if not token:
                audit.log("login", result="fail", ip=client_ip(request), user=guard.DEMO_USER,
                          reason="demo_denied", request_id=request.state.request_id)
                return JSONResponse({"detail": err}, status_code=403)
            return {"token": token, "expires_in": guard.SESSION_TTL,
                    "user": guard.DEMO_USER, "role": "customer", "tier": "demo"}

        @app.get("/api/me")
        def api_me(request: Request, x_session: str = Header(default="")):
            blocked, info = _gate(request, x_session, rate=False)
            if blocked:
                return blocked
            return {"user": info["user"], "role": info["role"], "tier": info["tier"]}

        @app.post("/api/logout")
        def api_logout(request: Request, x_session: str = Header(default="")):
            ok = guard.logout(x_session, client_ip(request))
            if not ok:
                return JSONResponse({"detail": "会话已经失效了"}, status_code=401)
            return {"status": "ok"}

        # ------------------------------------------------------------ 本地流水线（兼容旧接口）
        @app.post("/api/decide")
        def api_decide(payload: dict, request: Request, x_session: str = Header(default="")):
            blocked, _ = _gate(request, x_session)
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

        def _save_upload(f: UploadFile):
            f.file.seek(0, 2)
            size = f.file.tell()
            f.file.seek(0)
            if size > guard.MAX_FILE:
                return None, JSONResponse({"detail": "文件太大了, 最多 8MB"}, status_code=400)
            import tempfile
            import shutil
            suffix = os.path.splitext(f.filename or "")[1].lower()[:8]
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
            shutil.copyfileobj(f.file, tmp)
            tmp.close()
            return tmp.name, None

        @app.post("/api/decide-file")
        async def api_decide_file(f: UploadFile, request: Request, x_session: str = Header(default="")):
            blocked, _ = _gate(request, x_session)
            if blocked:
                return blocked
            path, err = _save_upload(f)
            if err:
                return err
            try:
                t0 = time.time()
                try:
                    profile = doc_agent.import_file(path)
                except SystemExit as e:
                    return JSONResponse({"detail": str(e)}, status_code=400)
                profile["source_file"] = f.filename or profile.get("source_file", "")
                card = decide("", profile=profile)
                store.record({"file": f.filename or "upload"}, card, int((time.time() - t0) * 1000), source="file")
                audit.log("decision", result="ok", ip=client_ip(request), source="file",
                          request_id=request.state.request_id)
                return card
            finally:
                os.unlink(path)

        # ------------------------------------------------------------ agent
        def _sse(events, ctx, t0, locked=False):
            """把事件流包成 text/event-stream。运行结束时落库 + 审计。locked=True 时结束后释放运行锁。"""
            def gen():
                try:
                    for ev in events:
                        yield "data: " + json.dumps(ev, ensure_ascii=False, default=str) + "\n\n"
                except Exception as e:  # noqa: BLE001
                    yield "data: " + json.dumps({"type": "error", "message": f"运行出错: {type(e).__name__}"},
                                                ensure_ascii=False) + "\n\n"
                finally:
                    if locked:
                        ctx.busy.release()
                if ctx.final is not None and not getattr(ctx, "_recorded", False):
                    ctx._recorded = True
                    summary = (ctx.safe.text[:120] if (ctx.safe and ctx.source == "text")
                               else f"文件导入（{os.path.splitext(ctx.file_name)[1].lower() or '未知格式'}）")
                    store.record_agent(ctx.final, summary, int((time.time() - t0) * 1000), source=ctx.source)
                    audit.log("agent_run", result="ok" if not ctx.final.get("failed") else "fail",
                              user=ctx.user, run_id=ctx.run_id, engine=ctx.engine,
                              egress=ctx.gate.summary(), steps=ctx.tool_calls)
            return StreamingResponse(gen(), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        def _new_gate():
            kb = private_store.snapshot()
            return kb, egress_mod.EgressGate(secrets=kb.secret_strings(), numeric_secrets=kb.secret_numbers())

        @app.post("/api/agent/run")
        def api_agent_run(payload: dict, request: Request, x_session: str = Header(default="")):
            blocked, info = _gate(request, x_session)
            if blocked:
                return blocked
            text = (payload.get("text") or "").strip()
            if not text:
                return JSONResponse({"detail": "先把货描述一下"}, status_code=400)
            if len(text) > guard.MAX_TEXT:
                return JSONResponse({"detail": "描述太长了, 压到 2000 字以内"}, status_code=400)
            ok, msg = guard.allow_run(client_ip(request))
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            kb, gate = _new_gate()
            ctx = agent_runner.new_context(parser_agent.parse(text), info["user"], info["role"], info["tier"],
                                           original_text=text, kb=kb, gate=gate)
            return _sse(agent_runner.drive(ctx), ctx, time.time())

        @app.post("/api/agent/run-file")
        async def api_agent_run_file(f: UploadFile, request: Request, x_session: str = Header(default="")):
            blocked, info = _gate(request, x_session)
            if blocked:
                return blocked
            ok, msg = guard.allow_run(client_ip(request))
            if not ok:
                return JSONResponse({"detail": msg}, status_code=429)
            path, err = _save_upload(f)
            if err:
                return err
            kb, gate = _new_gate()
            try:
                try:
                    profile = doc_agent.import_file(path, gate=gate)
                except SystemExit as e:
                    return JSONResponse({"detail": str(e)}, status_code=400)
            finally:
                os.unlink(path)
            name = os.path.basename(f.filename or "upload")[:80]
            profile["source_file"] = name
            ctx = agent_runner.new_context(profile, info["user"], info["role"], info["tier"], source="file",
                                           file_text=profile.get("raw", ""), file_name=name, kb=kb, gate=gate)
            return _sse(agent_runner.drive(ctx), ctx, time.time())

        @app.post("/api/agent/answer")
        def api_agent_answer(payload: dict, request: Request, x_session: str = Header(default="")):
            blocked, info = _gate(request, x_session)
            if blocked:
                return blocked
            ctx = agent_runner.get_run(str(payload.get("run_id") or ""), info["user"])
            if ctx is None:
                return JSONResponse({"detail": "这次运行已经过期, 重新提交一次"}, status_code=404)
            value = str(payload.get("value") or "").strip()[:100]
            if not value:
                return JSONResponse({"detail": "回答不能为空"}, status_code=400)
            # 拿到运行锁才往下走: 连点两次"回答"或两个标签页同时回答, 只有一个会生效
            if not ctx.busy.acquire(blocking=False):
                return JSONResponse({"detail": "这次运行正在处理上一个回答"}, status_code=409)
            if not ctx.pending or str(payload.get("ask_id") or "") != ctx.pending.get("ask_id"):
                ctx.busy.release()
                return JSONResponse({"detail": "这道题已经回答过了, 或者不是当前的问题"}, status_code=409)
            # 运行中账号被降权: 续跑按当前角色投影（运行开始时的角色不作数）
            ctx.role, ctx.tier = info["role"], info["tier"]
            return _sse(agent_runner.resume(ctx, value), ctx, ctx.created, locked=True)

        @app.get("/api/agent/run/{run_id}")
        def api_agent_get(run_id: str, request: Request, x_session: str = Header(default=""), view: str = ""):
            blocked, info = _gate(request, x_session, rate=False)
            if blocked:
                return blocked
            ctx = agent_runner.get_run(run_id, info["user"])
            if ctx is None:
                return JSONResponse({"detail": "没有这次运行, 或者已经过期"}, status_code=404)
            role = info["role"]
            if view == "customer":
                role = "customer"  # 内部账号可以预览客户视角; 客户账号本来就是客户视角
            events = [agent_runner.for_role(e, role) for e in ctx.events if e["type"] != "final"]
            card = agent_render.for_role(ctx.final, role) if ctx.final else None
            return {"run_id": ctx.run_id, "done": ctx.done, "pending": ctx.pending, "events": events,
                    "card": card, "view_role": role}

        def _finished_run(payload, info):
            ctx = agent_runner.get_run(str(payload.get("run_id") or ""), info["user"])
            if ctx is None:
                return None, JSONResponse({"detail": "这次运行已经过期, 重新提交一次"}, status_code=404)
            if ctx.final is None or ctx.final.get("failed"):
                return None, JSONResponse({"detail": "方案还没出来"}, status_code=409)
            return ctx, None

        @app.post("/api/agent/zhida")
        def api_agent_zhida(payload: dict, request: Request, x_session: str = Header(default="")):
            """出卡后页面再来取: 知乎直答对这类货、这个目的地的综合答案。只给人看, 不改决策。"""
            blocked, info = _gate(request, x_session)
            if blocked:
                return blocked
            ctx, err = _finished_run(payload, info)
            if err:
                return err
            out = agent_community.zhida_for_run(ctx)
            audit.log("zhihu_zhida", result=out.get("status"), user=info["user"], run_id=ctx.run_id,
                      cached=bool(out.get("cached")))
            return out

        @app.post("/api/agent/share")
        def api_agent_share(payload: dict, request: Request, x_session: str = Header(default="")):
            """经验回流知乎: 生成去标识的经验帖草稿 + 适合回答的知乎问题。系统不替用户发帖。"""
            blocked, info = _gate(request, x_session)
            if blocked:
                return blocked
            ctx, err = _finished_run(payload, info)
            if err:
                return err
            out = agent_community.share_draft(ctx)
            audit.log("share_draft", result="blocked" if out.get("blocked") else "ok", user=info["user"],
                      run_id=ctx.run_id, questions=len(out.get("questions") or []))
            return out

        @app.get("/api/intel/radar")
        def api_intel_radar(request: Request, x_session: str = Header(default="")):
            """出海热点雷达: 知乎热榜里和外贸相关的条目（全站共用 30 分钟缓存）。"""
            blocked, _ = _gate(request, x_session, rate=False)
            if blocked:
                return blocked
            return agent_community.radar()

        @app.get("/api/rules")
        def api_rules(request: Request, x_session: str = Header(default="")):
            blocked, _ = _gate(request, x_session, role="internal", rate=False)
            if blocked:
                return blocked
            return {"rules": private_store.rules_view(internal=True), "kb_version": private_store.snapshot().version}

        @app.post("/api/rules/{rule_id}")
        def api_rule_toggle(rule_id: str, payload: dict, request: Request, x_session: str = Header(default="")):
            blocked, info = _gate(request, x_session, role="internal")
            if blocked:
                return blocked
            enabled = payload.get("enabled")
            if not isinstance(enabled, bool):
                return JSONResponse({"detail": "enabled 必须是 true 或 false"}, status_code=400)
            if not private_store.set_rule_enabled(rule_id, enabled):
                return JSONResponse({"detail": "没有这条规则"}, status_code=404)
            audit.log("rule_toggle", result="ok", user=info["user"], rule=rule_id, enabled=enabled,
                      ip=client_ip(request))
            return {"rules": private_store.rules_view(internal=True), "kb_version": private_store.snapshot().version}

        @app.get("/api/stats")
        def api_stats(request: Request, x_session: str = Header(default="")):
            blocked, _ = _gate(request, x_session, role="internal")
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
            return {"status": "ok", "service": "fulfillment-compass", "env": CFG.env,
                    "decisions": store.stats()["total"]}

        @app.get("/api/audit")
        def api_audit(request: Request, x_session: str = Header(default=""), n: int = 20):
            """最近 n 条安全审计。只有内部账号能看。"""
            blocked, _ = _gate(request, x_session, role="internal")
            if blocked:
                return blocked
            return {"events": audit.tail(min(max(n, 1), 200))}
    except _cfgmod.ConfigError as e:
        app = None
        print(f"[配置错误] {e}", file=sys.stderr)
    except ImportError:
        app = None  # fastapi 未安装时只保留 CLI
