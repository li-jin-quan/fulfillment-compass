# 现场怎么演示

## 先把话说死

不做注册、不上 Vue、不上小程序。一个地址打开，输一次账号密码就能用。

评委要的是 30 秒内看到东西，弹个注册框当场劝退。Vue 得 npm build，现场网络一抖就翻车；小程序得提审、得授权，来不及，也不是评委想用的东西。现在这个单文件页面够看，最稳。

## 账号密码

- 账号：`admin`
- 密码：现场演示密码，找负责人要

登录前先把滑块拼图拖开，拖对了才让输账号密码；拼图凭证一次性的，用掉就作废。代码里不写密码明文，只存哈希，所以文档里也不贴。输一次换 token，存在当前浏览器标签页，关掉标签页就得重新登。看板 `/stats` 用同一套账号密码，不用另设。

要换成自己的密码，用 `python -m src.config --hash "新密码"` 生成哈希，填进 `ADMIN_PASSWORD_HASH`。这个密码别往外部群里发。登出按钮在右上角，点了会话立刻作废。

## 三种演示方式（按稳的程度排）

### 1. 本机演示 —— 断网都能跑

```bash
pip install -r requirements.txt
uvicorn src.main:app --host 127.0.0.1 --port 8000
```

浏览器开 `http://127.0.0.1:8000`。页面和接口是同一个服务，不用再开 http.server，也不用配跨域。

不配 `LLM_API_KEY` 就是纯本地规则模式，一分钱不烧，结果照出。现场网络烂也无所谓。

### 2. 给评委远程看

起服务时挂个内网穿透（frp / cloudflared 都行），把生成的链接发过去。

```bash
LLM_DAILY_LIMIT=60 \
uvicorn src.main:app --host 0.0.0.0 --port 8000
```

评委开链接 → 顶部出现登录框 → 输账号密码 → token 存在他自己浏览器里，后面不用再输。

### 3. 兜底录屏

提前录一段 90 秒：登录 → 一句话输入 → 四张卡依次亮 → 导入一份 Excel → 出决策卡。现场真挂了直接放录像，别在台上调环境。

## token 会不会被刷爆

闸门集中在 `src/guard.py`。 limiter / 预算 / 缓存是内存态，重启归零 —— 一场演示一副干净牌；会话和审计落 SQLite，重启还在。

| 闸门 | 默认 | 环境变量 | 挡什么 |
|---|---|---|---|
| 滑块拼图 | 一次性凭证绑 IP、90 秒过期 | `CAPTCHA_TTL` | 脚本直接撞登录接口 |
| 登录锁定 | 连错 5 次锁 15 分钟 | `LOGIN_MAX_FAIL` / `LOGIN_LOCK_MIN` | 猜密码 |
| 登录门 | admin / 现场密码，哈希校验 | `ADMIN_USER` / `ADMIN_PASSWORD_HASH` | 链接被转到群里乱传 |
| 服务端会话 | 只存 token 哈希，可登出撤销 | `SESSION_IDLE_MIN` / `SESSION_MAX_HOURS` | token 泄露后没法收回来 |
| IP 限流 | 8 次/分钟 | `DEMO_IP_LIMIT` | 脚本狂点 |
| 每日预算 | 60 次 LLM 调用 | `LLM_DAILY_LIMIT` | token 烧穿 |
| 结果缓存 | 同输入只问一次 | 无 | 重复演示重复扣钱 |
| 审计留痕 | JSON Lines 写 `data/audit.log` | `AUDIT_LOG` | 出事查不到谁干的 |

拼图是本地生成的，断网也能出图；缺口横坐标只留在服务端，前端拿不到答案，凭证必须同 IP 用。每次响应都带安全头（CSP / nosniff / 禁止 iframe）和请求 ID，出问题按 ID 捞审计日志。再加两个硬上限：文本 2000 字，文件 8MB。

**预算用完不报错**，自动切回本地规则，页面照出决策卡，右上角标签从「AI 在线」变成「本地规则」。评委看到的是产品降级，不是 500 错误页。

还有一条最要紧的：**演示环境别放真 key**。规则兜底本来就能跑完整链路，归类那一步准一点不准一点，不影响讲清楚痛点和解法。真要体现 LLM，用一段提前录好的调用结果，或者把 key 限制在几十块的额度里。

## 环境变量一览

```bash
APP_ENV              # demo（默认，可用内置密码）或 production（缺密钥直接拒启）
ADMIN_USER           # 登录账号，默认 admin
ADMIN_PASSWORD_HASH  # python -m src.config --hash "密码" 生成；不填 = 内置演示密码
SESSION_SECRET       # 生产必填且 >= 32 字符；不填 = 每次启动随机
SESSION_IDLE_MIN     # 闲置多少分钟失效，默认 30
SESSION_MAX_HOURS    # 会话绝对有效期小时，默认 8
LOGIN_MAX_FAIL       # 连错几次锁定，默认 5
LOGIN_LOCK_MIN       # 锁定时长分钟，默认 15
CAPTCHA_TTL          # 拼图凭证有效期秒，默认 90
DEMO_IP_LIMIT        # 每 IP 每分钟次数，默认 8
LLM_DAILY_LIMIT      # 每天最多调几次模型，默认 60
LLM_API_KEY          # 不填 = 本地规则模式（演示推荐不填）
LLM_BASE_URL         # 默认 https://api.deepseek.com/v1
LLM_MODEL            # 默认 deepseek-chat
LLM_VISION_MODEL     # 图片识别模型，不填就用 LLM_MODEL
```

## 演示时怎么讲这套闸门

别讲「我们做了鉴权」，那是后台管理系统的词。讲这个：

> 这东西要是挂到公网，别人一晚上能把我们的模型额度刷穿。所以登录前得先拖开一张滑块拼图，挡住脚本直接撞接口；然后才是一个现场账号，不填手机号，登录发 token，后面每个请求都验。再加 IP 限流、每日预算、结果缓存。预算一到自动切本地规则，服务不会挂，页面不会白屏。真正省钱的是：本地规则本来就能把活干完，LLM 只用来把归类做准一点。
