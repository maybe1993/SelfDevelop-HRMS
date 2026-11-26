# 代录请假入口权限修复证据

2026-11-26，`FIXED / VERIFIED`，本轮`PASS / LIMITED-SCOPE`。先读[交付说明](../../operations/leave-create-permission-2026-11-26.md)。

- `verification.json`、`gate.json`：发布镜像、前端完整及专项回归、Safari、正式资料保护结论。
- `web-tests.json`：同一R3 builder分两段完整覆盖44文件297项，首段仅计算完整通过文件，未完成文件重新列入余下部分；专项19通过。5份发布文件逐份比对。
- `api-reuse.json`：后端运行、测试与不可变镜像沿用上一正式发布；`api-tests.json`完整两模式各1804为历史结果，本轮未重跑。
- `api-audit.json`、`web-audit.json`：分别使用API原构建清单和R3前端清单审计。新发布标签不是新建API镜像。
- `synthetic-verification.json`、`own-api.json`：49类资料保护、原请假保留、管理员正常代录一次、本人读取及两种代录403。
- `source-test-closeout.json`：276运行、129测试字节；哈希不替代测试。
- `formal-state.json`：正式新控制0、新字段空，213旧日报保留。
- `local-browser-hashes.json`：本机原始截图和页面文本哈希，原始件不入GitHub或服务器；截图为JPEG，沿用.png文件名。

服务器构建、完整日志、R1测试定位错误、旧版有效反例、R2来源标记失败、R3首段主动中止原件与回退资料，保存在`/opt/hrms-release-backups/leave-create-0b6fc03-20261126-r1`、`r2`、`r3`。测试进程数与资源调整不作性能证据。审批模板缺失的404准备过程单列保留，随后明确改用手工接口准备合成记录，未新增审批模板。口令、原始浏览器和正式业务原件不入仓库。
