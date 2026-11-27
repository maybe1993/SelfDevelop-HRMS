# 全系统文字检查证据

2026-11-27，`FIXED / VERIFIED`，`PASS / LIMITED-SCOPE`。先读[交付说明](../../operations/plain-language-2026-11-27.md)。

- `text-inventory.json`：语法树扫描52个页面/组件、4183段中文文字，所列技术术语无残留命中；不是“所有用户已经理解”的证明。
- `source-review.json`：23个服务端文件除中文字符串外结构不变。新增前端行为是中文错误提示、中文权限和字段说明，以及时间输入行；成功业务资料保持原样。
- `api-tests.json`：本轮开发、生产模式各1804项通过，使用R1原API完整镜像和R3冻结测试资料。
- `web-tests.json`：R3同一测试构建两组共50文件406项通过，含新增5项错误提示与原信息保留检查；5份发布产物与R2原Web完整镜像一致。
- `candidate-provenance.json`：R3仅改两处旧文字断言，API与Web不改镜像内容；原构建审计报告保留。
- `synthetic-verification.json`：59类资料仅明确加班设置改变，其他58类不变；员工只读前后全部一致；日志核对创建1次、修改1次，没有启用计算或改考勤工资。
- `browser-summary.json`：R1只读发现问题，R2完成修订回读、原生时间填写和员工检查；最终发布使用相同完整镜像，另补正式双账号只读。真实业务、全部隐藏状态和易用性验收没有冒称完成。
- `formal-preservation.json`及`final-check.json`：正式原39表、12设置、4报表账本及账号配置不变，213待重算保留。
- `local-browser-hashes.json`：只记录本机原件哈希，原件不上传；截图实际为JPEG，沿用.png文件名。菜单截图不可用时仅记录真实菜单文字。

R1前端人工停止；R1后端开发模式1803通过/1旧文字断言失败，生产未运行。R2前端首组229通过/1旧文字断言失败，其余未跑；原记录不覆盖。R3保留业务断言并修正文字预期后重新完整验证。既有jsdom/AntD和后端弃用提示留在原日志，不改写为无警告。

[47项待办](../../progress/project-todo.md)与[文字规范](../../operations/user-text-guide.md)。全项目最终验收仍未完成。
