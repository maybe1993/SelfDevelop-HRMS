# 豁免全勤只读预览证据

本轮`PASS / LIMITED-SCOPE`，实际豁免`NOT ENABLED`，H2-04仍`PARTIAL`。详见[交付说明](../../operations/attendance-exempt-full-preview-2026-11-25.md)。

- `verification.json`：发布、双账号、资料保护和清理后的最终核对。
- `api-tests.json`、`web-tests.json`、`targeted.json`：同一镜像完整回归及专项；测试数字另见最终验证。
- `locks-summary.json`、`locks.json`：两模式真实独立事务锁等待，不能当作压力测试。
- `source-test-closeout.json`、`api-audit.json`、`web-audit.json`：受测运行和仓库测试字节、发布产物比对。
- `safari-checks.json`：原生操作去敏结论与原始文件哈希，原始页面资料仅在本机。
- `demo-read.json`：隔离版本、三组候选、旧版兼容和权限回读。
- `formal-preservation.json`、`formal-freshness.json`：原39表/账号/原豁免一致，213待重算不改。
- `failures-summary.json`：R1/R2失败和中止，与R3最终结果分开。

服务器原件位于`/opt/hrms-release-backups/exempt-full-db43ed3-20261125-r3`；早期候选另存各自目录。仅去敏JSON入库，不上传业务原行、原生截图、数据库备份或登录资料。
