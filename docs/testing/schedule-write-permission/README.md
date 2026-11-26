# 排班页写入口权限修复证据

2026-11-26，`FIXED / VERIFIED`，本轮`PASS / LIMITED-SCOPE`。先读[交付说明](../../operations/schedule-write-permission-2026-11-26.md)。

- `verification.json`、`gate.json`：最终镜像、完整前端覆盖、Safari、正式资料与清理结论。
- `web-tests.json`：同一R2 builder，专项4文件38项＋余下41文件278项，合计45文件316项，集合不重叠、无遗漏。初始完整尝试主动中止，退出143及原件保留，其结果不计。5份静态文件逐份一致。
- `api-reuse.json`：API运行、测试和镜像不变；`api-tests.json`完整两模式各1804为历史结果，本轮未重跑。原构建清单用于API审计，R2清单用于Web审计。
- `synthetic-verification.json`：管理员原49表基线中排班和假别两表明确变化、47不变，原9条假别保留。原49表不含节假日，节假日前置依据是原生空列表；后补当前50表，只读请求前后全部一致，不补写早期SQL快照。
- `own-api.json`：三类读取成功、七种写入403；服务器另保留管理员操作后的两轮复核与全部原件。
- `source-test-closeout.json`：276运行、130测试字节；哈希不代替测试。
- `formal-state.json`：正式新控制0、新字段空，213旧日报保留。
- `local-browser-hashes.json`：本机原始页面文本和截图哈希，原件不入服务器或GitHub。截图为JPEG，沿用.png文件名；13号为名称未填的中间过程件，随后补齐才创建；29号为本人考勤读取过程，最终以30号确认件为准。

服务器原始日志、备份、R1专项3定位失败/35通过、旧镜像3失败/16未选、R2初始完整中止和辅助核对错误说明均保留在`/opt/hrms-release-backups/schedule-perm-0c49ec3-20261126-r1`及`r2`。临时口令及正式业务原件不入仓库，构建与测试资源限额不作性能证据。
