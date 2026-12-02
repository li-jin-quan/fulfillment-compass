# data/

公开的演示知识库（不需要任何外部接口）：

- `channels.json` — 渠道对外报价、时效、稳定性、可接货类、线路覆盖（`lanes`, 不写表示全线路）
- `hs_samples.json` — HS 编码样例、申报要素、查验风险、按目的地的资质、美国普通税率
- `fx_snapshot.json` — 汇率快照与结汇窗口
- `customs_docs.json` — 四类出口单证的作用与缺失后果（行业通用术语）
- `test_invoice.*` — 合成的示例发票（CSV / PDF / XLSX / TXT / 照片），页面上可下载试导入

`private/` — **私有知识库（合成演示数据）**，只在本地参与计算，永远不进模型请求：

- `channel_book.json` — 协议底价、承运商返点、客户返点档位、承运商名称、内部备注、一条私有渠道、金丝雀串
- `rules.json` — 带版本与生效期的规则（拦截渠道、加时效、调价、加查验风险、补单证）；`public_message` 给模型和客户看，`internal_note` 只给内部账号

生产环境把 `private/` 挂载进容器（`PRIVATE_KB_DIR`），不要打进镜像，也不要提交真实数据到代码仓库。

运行时生成的 `*.db`、`audit.log`、`intel_snapshot.json` 已被 `.gitignore` 忽略。
