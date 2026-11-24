# 日报及请假分页修复证据

状态：`PASS / LIMITED-SCOPE`；日报200/请假100截断`FIXED / VERIFIED`；专项500及人员候选200仍`OPEN`，H2-04仍`PARTIAL`。

- [最终验证](verification.json)、[Safari结论及本机哈希](safari-checks.json)。
- [后端完整测试](api-tests.json)、[后端排序/本人范围专项](backend-targeted.json)、[前端完整测试](web-tests.json)。
- [源码与测试哈希](source-test-closeout.json)、[API审计](api-audit.json)、[Web审计](web-audit.json)。
- [修复前与候选说明](failures-summary.json)、[去敏分页请求记录](proxy-pagination-summary.json)。
- [操作记录与审查范围](../../operations/attendance-record-pages-2026-11-24.md)。

最终R2后端两模式各1704项/专项各2项，前端248项/专项10项，5份产物比对；原始日志在服务器`/opt/hrms-release-backups/record-pages-9022d0c-20261124-r2`，R1仅初步构建及旧镜像失败记录独立保留。不是沿用上轮完整测试。

20人及102条直接准备的待批合成请假，非实际申请审批。组件Table替身不代替Safari真实分页；旧请求延迟保护为单元证据。未验200人浏览器、并发写入、原子快照或性能；未改考勤与工资业务。原始Safari只留本机。
