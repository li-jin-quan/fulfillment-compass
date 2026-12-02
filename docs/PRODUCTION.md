# 履约罗盘 · 部署说明（公网体验链接用这份）

> 比赛要求提交"评委无需本地环境即可完整体验"的链接。AiWorks 一键部署只支持 Node 后端且不支持数据库，本项目是 Python + SQLite，所以用**云主机 / CloudBase 云托管跑 Docker**。

---

## 一、安全基线（这次改造之后的）

| 块 | 内容 | 文件 |
|---|---|---|
| 启动校验 | 生产缺密码哈希或会话密钥直接拒绝启动 | `src/config.py` |
| 账号与角色 | 多账号；internal / customer 两种角色；每个账号可配同时在线会话数 | `USERS_JSON` |
| 滑块拼图 | 一次性凭证绑 IP、90 秒过期、出题限流 | `src/guard.py` |
| 会话 | 服务端会话（只存 token 哈希）、可撤销、闲置 30 分钟 / 绝对 8 小时 | `src/session.py` |
| 角色隔离 | 规则、看板、审计接口只对内部账号开放；客户账号的卡片和事件流在服务端裁掉内部字段 | `src/main.py` `src/agent/render.py` |
| 出站口 | 所有发往模型 / 知乎的内容统一检查，机密命中整次拦截 | `src/privacy/egress.py` |
| 私有知识库 | 只读挂载，不进镜像 | `docker-compose.yml` |
| 落库 | 只存脱敏摘要，不存文件名 | `src/store.py` |
| 审计 | 登录、拒绝、决策、规则开关、每次运行的出站统计，JSON Lines | `src/audit.py` |
| 安全响应头 | CSP / nosniff / DENY / no-referrer / 请求 ID；生产加 HSTS | `src/main.py` |

## 二、上线步骤

```bash
git clone <仓库> && cd fulfillment-compass
cp .env.example .env
# 哈希里有 $, Docker Compose 会把它当变量展开、截断哈希: .env 里的哈希和 USERS_JSON 一律用单引号包起来
python -m src.config --hash "管理员密码"     # 填 ADMIN_PASSWORD_HASH='...'

python -m src.config --hash "评委测试密码"   # 填进 USERS_JSON 的 judge
python -m src.config --hash "客户测试密码"   # 填进 USERS_JSON 的 buyer
python -c "import secrets; print(secrets.token_hex(32))"   # 填 SESSION_SECRET
# 可选: LLM_API_KEY / LLM_BASE_URL / LLM_MODEL（OpenAI 兼容、支持函数调用）
# 可选: ZHIHU_ACCESS_SECRET（developer.zhihu.com 个人中心新建）
mkdir -p var
docker compose up -d
curl -s localhost:8000/api/health
```

私有知识库从 `data/private/` 只读挂载到容器 `/app/private`；运行时数据（库、审计、情报快照）在 `./var/`。

**从旧版升级**：旧版把决策库放在 `./data/decisions.db`。升级后先迁移（迁移时会把旧记录里的原文换成脱敏摘要、文件名只留扩展名，可重复执行）：

```bash
DECISIONS_DB=var/decisions.db python -m src.store --migrate data/decisions.db
```

升级后旧会话会全部失效（会话表新增了凭据指纹），所有人重新登录一次即可。

## 三、投产前检查清单（一条都别跳）

1. `APP_ENV=production`（仓库公开，demo 模式的内置演示密码不安全）
2. `ADMIN_PASSWORD_HASH`、`USERS_JSON` 里的哈希都是现生成的，并且在 `.env` 里用单引号包住（否则启动会报"哈希格式不对"）；测试账号的 `max_sessions` 调大到评委人数以上
3. `SESSION_SECRET` 至少 32 字符、固定写在 `.env`（每次随机会让所有人掉线）
4. 前面有 nginx 时 `TRUST_PROXY=1`；没有反代时保持 0
5. `curl -I https://你的域名/api/health` 看响应头：HSTS / CSP / nosniff / X-Frame-Options
6. 用客户测试账号登录：`/api/rules`、`/api/stats`、`/api/audit` 都应是 403；决策卡里没有"内部：底价与毛利"
7. 用内部账号跑一次「加急耳机 · 超预算」，右栏出站记录展开看一遍，确认没有底价、承运商名称
8. 退出登录后用旧 token 打 `/api/me`，必须 401
9. 私有规则全部恢复默认

> 配置不合规时服务**启动即报 `ConfigError` 退出**，不会默默降级到不安全模式。

## 四、接域名 + HTTPS

1. `nginx.conf.example` 复制成 `nginx.conf`，把 `your-domain.com` 换成真域名（2 处）。里面已经关掉了代理缓冲（agent 轨迹是流式返回的）
2. 打开 `docker-compose.yml` 里的 `nginx` 段；`.env` 里 `TRUST_PROXY=1`
3. 首次申请证书：
   ```bash
   mkdir -p certbot/conf certbot/www
   docker run --rm -it -p 80:80 -v "$PWD/certbot/www:/var/www/certbot" \
     certbot/certbot certonly --standalone -d 你的域名 \
     --email 你的邮箱 --agree-tos --no-eff-email
   ```
4. `docker compose up -d`，浏览器开 `https://你的域名/`

## 五、模型与知乎

- **模型**：建议接真 key（这是"AI 场景价值"的核心），用 `LLM_DAILY_LIMIT` 和 `AGENT_DAILY_RUNS_PER_IP` 控制花费。额度用完自动切本地规划，不报错。不支持函数调用的模型会自动改用 JSON 动作协议。
- **知乎**：`ZHIHU_ACCESS_SECRET` 配上后，agent 每票货会调 2 次知乎搜索 + 最多 2 次问题回答；出卡后页面再调 1 次直答；用户点"生成经验帖"时调 1–2 次问题推荐；首页雷达调热榜（必要时加 1 次搜索），agent 读同一份雷达缓存。成功结果存进 `INTEL_SNAPSHOT`，现场断网时用快照。
- **知乎额度**：热榜、直答、问题发现（问题推荐 + 问题回答）每天各 100 次，搜索 5000 次。代码里的保护：热榜全站 30 分钟缓存（取不到也缓存 5 分钟）、每天最多 60 次；直答按问题缓存 24 小时、每天最多 60 次；问题发现按问题缓存 24 小时、每天最多 80 次（环境变量 `ZHIHU_DISCOVERY_CAP` 可调；未实名账号官方只有 10 次，部署时设成 8），其中四分之一只留给用户点"生成经验帖"时的问题推荐（北京时间按天计）。很多人同时打开首页或同时点同一个直答，只会打一次知乎。同一个示例被很多评委反复点，只会用掉一次额度。
- **上线前预热**：部署后用内部账号把首页几个示例各跑一遍、点一次"生成经验帖"，让快照里有数据（搜索快照按"近 N 天"记，前一天预热、第二天断网也能回放）；`INTEL_SNAPSHOT` 放在持久化卷上（默认 `./var/`），不要提交进仓库（`.gitignore` 已忽略 `data/intel_snapshot.json`）。

## 六、数据在哪

- 决策库、会话库、审计日志、情报快照：`./var/`（容器内 `/app/var`）
- 私有知识库：`./data/private/`（容器内 `/app/private`，只读）
- 看原始统计：内部账号打开 `/stats`

## 七、诚实边界（对外别吹过头）

- ✅ "会追问、会重规划的履约 agent；客户隐私和底价不出站，每次出站可审计；角色隔离；模型不可用时本地规划兜底"
- ❌ 别说"企业级报关系统""AI 自动报关""百分之百脱敏"：识别器有漏检可能，所以才把出站内容摆出来给人看；渠道价格和规则是合成演示数据
