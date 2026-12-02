# Fulfillment Compass（履约罗盘）

**会追问、会改主意，但碰不到你底价的跨境履约 agent。**

说一句货的情况或丢一张发票，agent 一步步调用工具：HS 归类、查资质、筛渠道、算到岸成本；缺信息先问你，超预算自己改成分批方案；最后出一张决策卡（渠道、报关预检、到岸成本、补货、结汇、知乎社区经验）。

它会去知乎读同类货、同目的地近半年的实战经验：多个独立来源印证的"社区共识"才会生效，而且只会让方案更稳（补资质、调高查验风险、给海运段加时效缓冲），每处改动都能点回原帖。出卡后还能看知乎直答的综合说法、一键生成去掉客户信息的经验帖回答知乎上的问题；首页的"出海雷达"列出知乎热榜里和外贸相关的话题。

客户隐私在本地脱敏，协议底价、返点、承运商、内部规则只在本地计算；每一次发给外部的内容都在页面右栏实时列出、可展开核对。

Team: 履约罗盘 | Track: AI × 出海 | Event: Zhihu Hackathon S3, Bay Area Season

## 本机运行

```bash
pip install -r requirements.txt
pip install -r requirements-ocr.txt      # 可选: 图片发票本地 OCR（约 200MB）
uvicorn src.main:app --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000`。不配任何密钥也能跑：本地规划器用同一套工具，照样追问、重规划、出卡。

接模型（OpenAI 兼容、支持函数调用）和知乎开放平台：

```bash
export LLM_API_KEY=... LLM_BASE_URL=https://api.deepseek.com/v1 LLM_MODEL=deepseek-chat
export ZHIHU_ACCESS_SECRET=...           # developer.zhihu.com 个人中心新建
```

账号：demo 模式下只有内置的 `admin`；评委测试账号（内部 / 客户两种角色）用 `USERS_JSON` 配置，见 `.env.example`。公网部署见 `docs/PRODUCTION.md`。

给评委看：设 `DEMO_OPEN=1` 后登录页会多一个「评委演示 · 免登录直接体验」，或在链接后加 `?demo=1` 直接进（客户视角，内部接口仍 403）。详见 `docs/DEMO.md`。

命令行：

```bash
python src/main.py --agent "1000件蓝牙耳机 货值5万美元 加急 发美国 运费预算不超1.1万美元"   # agent, 会在终端里追问
python src/main.py "1000件蓝牙耳机 货值5万美元 200kg 发美国"                             # 本地流水线, 零依赖
python src/main.py --file data/test_invoice.xlsx --agent
```

## 从哪开始读

1. `docs/ARCHITECTURE.md` — 数据怎么流、模型用在哪不用在哪
2. `docs/PRIVACY.md` — 隐私与商业机密：分级、出站口、盲区与对策、分级落地
3. `src/agent/tools.py` — 8 个工具：模型看到什么、真值留在哪
   - `src/intel/signals.py` — 知乎内容怎么变成"社区共识"、能改什么不能改什么
   - `src/agent/community.py` — 知乎直答、经验帖草稿、出海雷达
4. `src/agent/runner.py` — 驱动循环、追问暂停续跑、兜底切换
5. `src/agent/policy.py` — 方案复核
6. `src/privacy/egress.py` — 出站口
7. `src/knowledge/private_store.py` — 私有知识库（渠道账本 + 规则本）
8. `src/agents/` + `src/cost_engine.py` — 确定性业务计算
9. `web/index.html` — 单文件页面

一条规矩：**判断交给模型，算钱留在代码；机密不进上下文。** 模型挂了，卡照样出。

## 测试

```bash
python tests/test_pipeline.py   # 业务流水线与回归（76）
python tests/test_api.py        # 登录、会话、安全头、限流、落库（47）
python tests/test_privacy.py    # 识别、脱敏还原、白名单、出站口、注入（176）
python tests/test_zhihu.py      # 知乎开放平台客户端（87）
python tests/test_zhihu_discovery.py  # 知乎热榜、问题推荐、问题回答、时间过滤、每日上限（96）
python tests/test_agent.py      # agent 规划、重规划、追问、注入、零泄露、角色、接口（157）
python tests/test_signals.py    # 社区共识的门槛、过滤、适用范围、只收紧（37）
python tests/test_community.py  # 知乎经验进决策、直答、经验帖、雷达及接口（104）
```

不联网、不需要真密钥：模型和知乎接口都用假实现回放。

## 文档

- `docs/PLAN.md` — 产品说明计划书（提交用草稿）
- `docs/DEMO.md` — 评委体验路线、账号、额度闸门
- `docs/ROADSHOW.md` — 3 分钟路演稿与 QA
- `docs/PRODUCTION.md` — 公网部署与投产检查清单

## 诚实边界

辅助决策建议，不替代报关行，不出具法律效力报关单，不承诺税率结果。渠道报价、协议底价和规则是合成演示数据。敏感信息识别基于规则，可能漏检，所以每一次出站都摆在页面上供核对，机密数据由出站口硬拦截。

## Timeline

- 作品提交 2026-12-05 10:00 — 12-07 10:00
- 初审 12-07 — 12-11，前 15 名 12-19 深圳路演
