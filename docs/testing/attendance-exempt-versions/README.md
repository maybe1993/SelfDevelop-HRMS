# 考勤豁免核对版本证据

`PASS / LIMITED-SCOPE`；核对版本`IMPLEMENTED / LIMITED-SCOPE`；H2-04仍`PARTIAL`，实际豁免尚未启用。

- [最终核对](verification.json)、[Safari去敏摘要](safari-checks.json)、[实际账号权限](demo-read.json)。
- [完整后端](api-tests.json)、[版本专项](backend-targeted.json)、[实际事务等待](locks-summary.json)、[完整前端](web-tests.json)。
- [源码测试清单](source-test-closeout.json)、[API审计](api-audit.json)、[Web审计](web-audit.json)。
- [候选及失败记录](failures-summary.json)、[代理请求摘要](proxy-summary.json)、[正式资料保留](formal-preservation.json)。
- [本轮交付](../../operations/attendance-exempt-versions-2026-11-25.md)。

最终R2后端两模式各1751、版本专项各28/真实等待各4；前端269/专项8、5份产物比对。R1人工停止的完整回归不算通过，按钮反例2失败/6跳过保留。

R1准备5份，R2同库回读后另存1份；3名合成员工、1条合成锁定。43类业务核对仅准备锁定改变两类，草稿单独核对。部门只认直属人员，原设置移除不删核对历史。原始Safari仅留本机，未验200人浏览器、实际业务或并发压力和性能。
