# 任务清单（分工草案）

> 先拉取仓库看架构，再确认各自任务。有不合适的地方直接说，我们调。

## 基础（两人都做，今晚完成）
1. 接受 GitHub 邀请（邮箱 / GitHub 通知里点 Accept）
2. `git clone https://github.com/li-jin-quan/fulfillment-compass.git`
3. 看 `README.md` + `docs/ARCHITECTURE.md`，在群里回一句你对架构的理解

## 分工草案 A（建议 luv / skyingci）
- **负责**：渠道 Agent + 前端决策卡
- 交付：
  - `src/agents/channel_agent.py`：读 `data/channels.json`，按成本/时效/稳定性打分，输出 Top3
  - `web/index.html`：一个输入表单 + 一页决策卡展示
- 学习点：多维打分如何设计权重、如何把结构化数据渲染成人能看的卡

## 分工荅案 B（建议 Nullix / edgeflyer）
- **负责**：报关 Agent + 仓储/支付模块
- 交付：
  - `src/agents/customs_agent.py`：读 `data/hs_samples.json`，输出 HS 编码候选 + 申报要素 + 风险
  - `src/agents/ops_agent.py`：补货量 + 结汇窗口（先用简单规则）
- 学习点：如何把行业知识编码成规则、如何让 LLM 输出可验证的结构化结果

## 教练（我负责）
- 解析 Agent + 成本引擎 + 依据库包装
- 两人交付合进来后，我做最终联调和拿奖说轮

## 时间线
- 今晚~12-04（工作日晚间）：各模块预制，12-04 前完成可运行版
- 12-05 10:00 ~ 12-07 10:00：提交窗口，只做联调 + 上传
- 12-11：前 15 入围公布；12-19：深圳决赛路演
