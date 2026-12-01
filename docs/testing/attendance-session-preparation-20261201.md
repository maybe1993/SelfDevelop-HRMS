# 考勤检查的会话与补卡账号准备修正

本批基于主整合 `385fbcd`，只修改3份测试准备代码和本说明，不改应用、认证、业务规则、权限、Safari或服务器。原业务和权限断言保持。当前只做静态检查，尚未运行本地或服务器测试。

## 原失败保留

原R18为 `parallel-final-access-6423bbe-20261201-r18`，657份来源，镜像 `sha256:41fc3762fcee361a4375e4406f2095ca099214c41fb8e41503bc2a6aa09ee469`。第一种设置development实际3156通过、5失败、45准备错误，另一种设置未执行；不是完整通过。原日志指纹为 `455552f2ad03365de532149d23ddac50f216c8813e3072d5edcdb3877438378f`，原记录不重写。

归档的45项均为setup阶段AttributeError，分布为 `test_attendance_locks.py` 3项、`test_day_policies.py` 10项、`test_overtime_cap.py` 21项、`test_overtime_intervals.py` 11项。它们经 `approved` 复用 `basis`，尚未进入本次业务断言。

另两项 `test_both_missing_punches_apply_and_revoke_as_one`、`test_device_correction_replaces_and_restores_original` 的精确原证据为：调用登录助手时，在 `portal_cookie_fixtures.py:11` 访问账号属性引发MissingGreenlet，不是AssertionError，也没有到后面的补卡业务结果判断。其余3项R18失败由主任务分别核对，不在本批改动范围。

## 修正内容

1. `basis` 原来新建一个包装对象，只转传db、client和业务字段，漏掉原夹具的真实Redis。下游正常登录助手访问 `s.redis` 时无法继续。本批明确转传同一Redis实例，不新建或替代会话服务。
2. 原sample初始化 `session_ids` 列表，basis转传同一列表。登录助手在原列表中append新会话，而非重新赋一个只留在包装对象中的新列表。因此登录后的检查即使失败，原sample的finally仍能清理本批登记的 `session:{sid}` 与 `csrf:{sid}`，再关闭客户端和连接；不扫描或删除无关会话。
3. 前面预期拒绝的请求会回滚共享测试会话，旧User对象可能有已过期属性。原登录助手在执行异步查询前就读取 `user.employee_id/status`，引发隐式数据库读取。现在先根据调用方明确提供的actor_id异步回读并刷新，再核对同一User对象、实际ID、员工关联及active状态，所有原身份条件都保留。
4. 两个补卡用例仍使用原来实际建立的reviewer账号，通过正常登录接口取得Cookie；随机有效口令、解除首次改密、`/auth/me`身份及员工关联、CSRF和Redis会话存在检查全保留。没有放行未知身份，没有虚构User/Redis会话，没有给Portal增加测试标记，也没有修改补卡通过、拒绝、撤销、工时或权限断言。

## 静态核对与待验范围

静态核对：3份修改文件可解析；所有原 `test_*` 函数的AST保持，两个补卡用例文件及四个准备错误模块的业务测试主体均不改；登录助手原有身份、登录和会话判断仍在。生产文件、原日志和冻结来源未修改。

服务器应复验原45项准备错误及两项补卡，并检查新会话清理；若只复验相关文件，结果仍属于该范围，不升级为完整通过。真实Cookie登录仍走核心认证；旧身份矩阵的原业务闭包保留，不能将它们另称完整角色权限验收。

尚未确认：本批未实际执行，因此不能保证47项目标已通过，准备修正后是否还会暴露业务失败或其他准备问题，须以新的服务器结果为准。也没有用本次静态分析解释R18其余3项失败，更没有新增Safari、完整或正式发布结论。
