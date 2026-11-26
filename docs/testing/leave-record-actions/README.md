# 请假记录操作修复证据

2026-11-26，问题`FIXED / VERIFIED`，本轮`PASS / LIMITED-SCOPE`。先读[交付说明](../../operations/leave-record-actions-2026-11-26.md)。

- `verification.json`、`gate.json`：最终镜像、完整回归、Safari、正式资料及清理结论。
- `api-tests.json`、`api-targeted.json`：本轮新API镜像在两模式完整各1804、专项各2通过。API由R1构建，R2只改前端测试等待，复用同一API完整镜像和新测试报告，不是复用上一正式版本的历史测试。
- `web-tests.json`：同一R2 builder的43文件、288项分两段完整覆盖，互不遗漏；首段7个完整通过文件保留，未完成文件不计，剩余36个以两个进程完成。前端专项3通过，发布文件逐份比对。
- `api-audit.json`、`web-audit.json`：API按R1原清单、Web按R2清单审计。
- `synthetic-verification.json`、`own-api.json`：49类资料失败保护、手工原编号恢复/撤销、原审批全字段保留和本人只读403。
- `source-test-closeout.json`：276运行、128测试字节；哈希不替代测试。
- `formal-state.json`、`local-browser-hashes.json`：正式新控制0、旧日报保留及本机原始截图/文本哈希。原始截图为JPEG，沿用.png名，只留本机；08号为未完成登录的过程件，正式员工最终回读为10/11号。

服务器原始构建、完整日志、R1及R2失败/中止记录和备份在`/opt/hrms-release-backups/leave-buttons-91be380-20261126-r1`及`r2`目录。口令、原始浏览器、正式业务原件不入GitHub。测试资源限额调整只为完成回归，不作性能证据。
