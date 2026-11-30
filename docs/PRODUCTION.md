# 履约罗盘 · 生产部署说明

> 这份是"真上线"用的。演示现场用 `DEMO.md` 那套（本机一个进程）就够。
> 域名 / LLM key 到位后照这份接，不用改代码。

---

## 一、这次企业级改造做了什么

| 块 | 内容 | 文件 |
|---|---|---|
| 启动校验 | 生产缺密码哈希或会话密钥直接拒绝启动，不带着隐患跑 | `src/config.py` |
| 密码哈希 | PBKDF2-SHA256 24 万轮；源码里没有默认密码，demo 哈希只在本机生效 | `src/config.py` |
| 滑块拼图 | 一次性凭证绑 IP、90 秒过期、出题限流，缺口坐标只在服务端 | `src/guard.py` + `/api/captcha` |
| 登录门 | 连续失败锁定、服务端会话、登录即轮换防会话固定 | `src/guard.py` + `src/session.py` |
| 会话撤销 |  token 只存哈希进 SQLite；支持登出、闲置 30 分钟、绝对 8 小时 | `POST /api/logout` |
| 审计日志 | 登录/拼图/拒绝/决策全部写 JSON Lines，不记明文密码和 token | `src/audit.py` + `/api/audit` |
| 安全响应头 | CSP / nosniff / DENY / no-referrer / 请求 ID，生产额外加 HSTS | `src/main.py` 中间件 |
| 决策落库 | 每次调用写 SQLite，记输入/品类/HS/引擎/耗时/成功，历史不丢 | `src/store.py` |
| 运行看板 | 总调用数、成功率、AI/规则占比、平均耗时、LLM 用量、最近10次 | `/api/stats` + `/stats` 页面 |
| 健康检查 | `/api/health` 带环境标识和决策计数，挂监控用 | `src/main.py` |
| API 测试 | 47 项：安全头/哈希/拼图/会话/锁定/审计/限流/落库/看板/上传 | `tests/test_api.py` |
| 容器化 | Dockerfile + docker-compose + nginx 反代样例 | 根目录 |
| 配置 | `.env.example` 集中管理密钥/限额/LLM key | 根目录 |

**测试**：pipeline 40 项 + API 47 项 = **87 项全绿**。

---

## 二、本地起生产服务（不要域名）

```bash
cd D:/jl/oss/hackathon-local
cp .env.example .env
# 生产部署先生成密码哈希并把 APP_ENV 改成 production：
#   python -m src.config --hash "你的强密码"
#   把输出整串填进 ADMIN_PASSWORD_HASH，SESSION_SECRET 填至少 32 字符随机串
docker compose up -d
```

- 决策页：`http://localhost:8000/`（admin 登录，密码见 `DEMO.md`）
- 看板：`http://localhost:8000/stats`（同一个账号登录）

Windows 也可以直接双击 `start.bat`（那是 demo 模式，别拿去对外）。

---

## 三、投产前检查清单（一条都别跳）

1. `APP_ENV=production` —— 少这一条，内置演示密码还开着
2. `ADMIN_PASSWORD_HASH` 用 `python -m src.config --hash` 现生成，不给默认值
3. `SESSION_SECRET` 至少 32 字符随机串，**固定写死在 .env**，别让它每次启动随机（否则所有人被踢下线）
4. `curl -I https://你的域名/api/health` 看响应头：HSTS / CSP / nosniff / X-Frame-Options 都要在
5. 登录后看 `/api/audit`，确认登录事件有留痕
6. 退出登录后再拿旧 token 打 `/api/stats`，必须是 401
7. 连错 5 次密码，第 6 次即使密码对也必须被锁

> 配置不合规时服务**启动即报 `ConfigError` 退出**，不会默默降级到不安全模式。这是故意的。

---

## 四、接域名 + HTTPS（域名到位后）

1. `.env` 里 `APP_ENV=production` / `ADMIN_PASSWORD_HASH` / `SESSION_SECRET` 三项必须齐，缺一启动就失败
2. `nginx.conf.example` 复制成 `nginx.conf`，把 `your-domain.com` 换成真域名（2 处）
3. 打开 `docker-compose.yml` 里注释掉的 `nginx` 段
4. 首次申请证书：
   ```bash
   mkdir -p certbot/conf certbot/www
   docker run --rm -it -p 80:80 -v "$PWD/certbot/www:/var/www/certbot" \
     certbot/certbot certonly --standalone -d 你的域名 \
     --email 你的邮箱 --agree-tos --no-eff-email
   ```
5. 续期（certbot 证书 90 天有效）：
   ```bash
   docker run --rm -v "$PWD/certbot/conf:/etc/letsencrypt" \
     -v "$PWD/certbot/www:/var/www/certbot" certbot/certbot renew
   docker compose exec nginx nginx -s reload
   ```
6. `docker compose up -d`，浏览器开 `https://你的域名/`

---

## 五、LLM key 要不要填

**演示现场：不填。** 本地规则兜底能跑完整链路，token 一分不烧，评委看到的是产品降级不是 500。

**真要接**（比如评委明确要求看 AI 归类能力）：
- `.env` 里填 `LLM_API_KEY` + `LLM_BASE_URL` + `LLM_MODEL`
- 图片识别再填 `LLM_VISION_MODEL`
- **务必设 `LLM_DAILY_LIMIT`**（默认 60），用完自动降级，链接被转发出去也烧不到飞起
- 看板页能实时看到今日用了几次

---

## 六、数据在哪

- 决策库：`data/decisions.db`（docker 里挂载到容器 `/app/data/decisions.db`）
- 想看原始记录：
  ```bash
  python -c "from src.store import stats; import json; print(json.dumps(stats(),ensure_ascii=False,indent=2))"
  ```
- 换库路径：环境变量 `DECISIONS_DB`

---

## 七、诚实边界（对外别吹过头）

这是**一套能跑的决策辅助系统**，不是生产级报关 SaaS。对外口径：
- ✅ "四位 Agent 接力、可导 Excel/PDF/图片、有登录和用量闸门、有运行看板"
- ❌ 别说"企业级报关系统""AI 自动报关"——`诚实边界` 字段里写得很清楚：辅助决策，不替代报关行，不出具法律效力报关单
