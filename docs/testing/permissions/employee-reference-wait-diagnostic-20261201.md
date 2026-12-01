# 原R19员工记录与账号关联：等待诊断准备

状态：`PREPARED_NOT_RUN`。本批只新增非 `test_` 文件名的显式诊断及本说明，未运行本地或服务器测试，未改应用、原测试或共用准备资料。

## 原失败保留，不预先归因

主任务确认原R19六文件第一种设置62项通过、1项失败、0ERROR，另一设置未执行。唯一失败是 `test_annual_payroll_api.py::test_employee_write_lock_keeps_account_reference_compatible[False]`，在观察等待处超时。原失败、日志及660来源保持。

旧观察只搜索 `UPDATE app_user`。静态看到当前 `rbac.update_user` 先执行 `SELECT Employee ... FOR KEY SHARE`，之后才应用账号变更，因此可能已经在正确员工处等待，只是旧观察没识别。但在取得实际数据库证据前，不将原1项改写为准备问题、应用通过或越权。

仅供原R19应用显式挂载诊断：

- API镜像：`sha256:c48a5d49e30e9c3ed80e1397ba62b8e16a237c46d743722c17cdb02b38760033`。
- 660来源清单SHA：`809b8181801484932340c8f5b08a52e38113e487ed9e2f73370c91225cc44657`。
- 新文件：`apps/api/tests/diagnostics/employee_reference_wait_probe.py`；函数 `test_employee_reference_wait_diagnostic_only`，参数仅 `[False, True]`，共两组。

诊断文件放在常规自动收集之外。主任务在服务器明确选择该文件，保留原R19应用及原测试目录，新文件只读挂载另计，不重建应用，不把结果拼成原六文件或完整检查。

## 两组分别证明什么

复用原 `annual_api → payroll_transactions → accounts`：真实独立PostgreSQL、Redis和正常登录Cookie。保留原 `lock_employees(..., no_key=...)`，不替换认证、锁助手或业务函数。

| 参数 | 必须取得的实际证据 |
| --- | --- |
| `False` | 独立holder只锁本次员工，取得其PID；同一holder必须直接阻塞账号请求，当前语句是员工的 `SELECT ... FOR KEY SHARE`，并由 `pg_stat_activity`、`pg_blocking_pids`、`pg_locks` 同时确认事务等待边及员工／账号表锁。不是全库任意等待或客户端暂停。释放后仍须原200且关联正确。 |
| `True` | 沿用原非键更新锁语义，holder未释放且事务仍在时，账号请求先200；另一个连接已能读到正确关联。然后才释放holder，不把“释放后才200”当兼容通过。 |

`RowShareLock` 只作为表锁辅助证据，不冒充行锁模式。行级引用等待的结论必须同时有实际 `FOR KEY SHARE` 语句、指定holder的阻塞关系和事务ID锁边。SQL正文与绑定值不从数据库返回；诊断只取连接号、时间标识和真假结果，公开输出不含时间标识、员工或账号ID、金额、Cookie、口令或SQL。

两组保留原200断言；比较24类业务表全字段快照，包含原工资明细、工资任务、个税累计与配置、社保、年度记录和考勤。账号只允许这次关联员工、登录版本加1及更新时间；其他账号、角色、权限和范围保持。原资料只在内存比较，失败时也不展开打印。

## 收尾边界

始终先回撤并关闭本次holder，再收齐账号请求，不取消外层Task充作事务回滚。正常诊断还要确认已观察的账号事务和锁已结束。

若释放holder后请求仍超时，只能对已观察的PID加原 `backend_start` 精确匹配后尝试取消该请求SQL，并核事务是否结束；这一分支始终报诊断失败，不作200或自动清理通过。没有定位、取消不确定或事务未结束时保留限制，不对其他连接批量处理。

根任务收到原镜像两组实际结果后，再决定旧观察是否适配。即使两组通过，也只证明这个员工引用锁场景，不替代原R19全部六文件、另一设置、最终同版完整、Safari、升级副本或正式发布。

## 静态保留出处

下列原文件逐字节保持；本次未导入应用或运行诊断。

| 文件 | SHA-256 |
| --- | --- |
| `apps/api/tests/test_annual_payroll_api.py` | `5921a5297986c0a9319520d5ac97464a62b3d2dc1eeeb6c27a661d4237773c51` |
| `apps/api/tests/test_hs02_sessions.py` | `84e9b27f05556cd59f4465323db4a0977a26a56b2fa64c63eb5d435a2594680c` |
| `apps/api/tests/test_payroll_transactions.py` | `12ec06a56d69e1075bdd6bec7e5b1b02dfbcf94191e64e2e529d4868c1bb5256` |
| `apps/api/tests/rbac_client.py` | `42f778a2720ee0fe101722011be32b7413d3fa07046d229fa8ab14ababd30f23` |
| `apps/api/app/api/rbac.py` | `3a70b0f1e40fff144aa44e88386be8ea3c550d78ab5fef33815a98ebc441213d` |
| `apps/api/app/services/attendance_freshness.py` | `bbeb930d6199b14602efa2798f9c4435f162fb3a10bc560a9b48b936a053b3ee` |
