# 豁免执行与日报、月报证据

2026-11-25，`PASS / LIMITED-SCOPE`。请先读[交付说明](../../operations/attendance-exempt-daily-basis-2026-11-25.md)。

- `verification.json`：最终镜像、完整回归、正式只读与清理结论。
- `source-test-closeout.json`：276份运行文件及126份测试哈希，不替代实际测试。
- `backend-wrapper-review.json`：外层脚本127与实际完整测试PASS分开记录，原异常退出保留。
- `api-tests.json`、`web-tests.json`、`targeted.json`、`locks.json`、`locks-summary.json`：同一最终镜像验证，真实等待仅4类。
- `safari-isolation.json`、`safari-checks.json`：操作阶段和只留本机的原始截图哈希；API准备与原生操作分开。
- `demo-verification.json`：45类隔离业务、90日报及3月报原字段保留；锁定历史为明确测试写入。
- `formal-preservation.json`、`formal-freshness.json`：原39表、账号、1条豁免及213待重算保护。
- `failures-summary.json`：R1–R8失败、中止及辅助错误；不把运行中或中止回归当通过。

原始浏览器与正式资料、备份、口令均不入库。服务器完整证据：`/opt/hrms-release-backups/exempt-daily-1cdaec3-20261125-r9`；镜像构建来源为1cdaec3加本轮改动，提交后封存源码须与受测运行/测试字节一致。H2-04仍PARTIAL，未验真实业务、设备、200人浏览器或性能；工资仍用原字段。
