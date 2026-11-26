# 出勤天数名称证据

2026-11-26，`PASS / LIMITED-SCOPE`。先读[交付说明](../../operations/attendance-day-labels-2026-11-26.md)。

- `verification.json`：本轮最终镜像、8项现有页面检查、正式只读及清理结论。
- `api-reuse.json`、`api-tests.json`：API同一镜像及原测试来源，报告保留原日期；本轮未重跑完整回归。
- `web-tests.json`：本次前端构建、现有页面检查及5份发布文件比对。
- `source-test-closeout.json`：276运行/126测试哈希，仅两份前端文件变化，不替代测试。
- `api-audit.json`、`web-audit.json`：API按原清单、前端按新清单审计。
- `demo-prep.json`：合成手工卡与正常接口生成的一小时资料，仅是展示准备。
- `safari-isolation.json`、`safari-checks.json`：只读操作与本机原始文本/截图哈希。
- `formal-freshness.json`：213份原日报待重算保留，未重算。

原始业务资料、口令、浏览器文本和截图不入库。服务器完整记录在`/opt/hrms-release-backups/day-labels-4520d6e-20261126-r1`；API测试原记录在上一R9目录。构建来源为4520d6e加本轮页面改动，最终提交封存须核对相同运行/测试字节。H2-04仍PARTIAL，未验新的跨夜/休息/多人组合、真实设备或性能。
