## 诊断位置补充

原R17专属探针现放在 `apps/api/tests/diagnostics/piecework_rbac_wait_chain_probe.py`，只改路径、代码字节保持。需要时对原镜像显式选此文件运行；常规回归不再要求已修复的旧等待链继续存在。原服务器R1的文件、指纹和Git历史不改，原15项权限断言及同账号真实正常/退出回归仍参加最终检查。

# 计件批次与角色改权的等待链诊断准备

状态：`PREPARED`。只新增一个诊断测试文件和本说明，不改应用、认证、原测试或共用准备资料，没有在本地或服务器运行。

基座：`efef10fa8ac226489c3a5fd4f8e8f7e3150467a7`。分支 `codex/piecework-rbac-lock-diagnostic-20261201`。

## 原R17结果保持

主负责人确认，原R17为648份来源，实际镜像是 `sha256:57694059354eb1746dd3506f85730d0d0ad85fb834c6f6e21b66ea3186727fb2`；不能使用旧R15镜像替代。

原15文件专项实际272项通过、3项失败、0项准备 `ERROR`，原日志 SHA-256 为 `9a8e557a02ee5983bf4cf88bd3f5e07642ceaf1b7858b92a3031e4e35c42b7e2`。三项都在原 `test_piecework_tax_waiting_access.py:314` 的管理员角色更新30秒超时，尚未到批次最终状态断言。超时不能直接当作已完成撤权后的业务越权；原失败和汇总照原件保留。

本批在同一R17应用上只读挂载新测试，不重建或修改应用。诊断收集成功不等于原三项或原15文件通过。

## 仅两项独立诊断

新增 `apps/api/tests/test_piecework_rbac_wait_chain_diagnostic.py`，函数 `test_piece_batch_role_wait_chain_diagnostic_only`：

- `none`：正常批次对照，不请求改权。
- `permission`：只检查原 `piece_batch/permission` 的真实等待链，不扩成显示权限或范围两项的实际结论。

复用原 `piece_tax_writer`、`operation_request`、`hold_insert_source`、`observed_insert_wait` 和 `normal_effect`。真实账号、Cookie、两名业务员工、第二人的旧版本外键等待以及原已锁工资采用的计件来源全部沿用，没有替换认证、暂停客户端或改变生产函数。

## 采集哪些实际证据

1. 独立 `holder` 持第二名员工的原 `PieceworkVersion FOR UPDATE`。本批次必须真实等在 `INSERT payroll_piecework_version`，通过 `pg_stat_activity`、`pg_blocking_pids` 及 `pg_locks` 验证源持锁事务到批次的事务ID等待边。
2. 批次仍等源版本时，单独尝试经办 `User FOR UPDATE NOWAIT`。只认可 `55P03`，立即回滚并释放探针；仅输出是否被阻塞，不输出账号编号、SQL或绑定值。这证明经办账号行在此时已受保护，不给探针留下新依赖。
3. `permission` 样本调用正常 `patch_role` 撤计件录入许可，核对角色确实只有这位批次经办成员。再从三个视图定位角色请求的真实 `SELECT User ... FOR UPDATE`，其直接阻塞者须是同一批次事务；同时确认批次仍等同一源持锁者、两个请求都没结束。

计件版本的 `created_by` 在原模型中引用 `app_user.id`。原应用按请求顺序逐人 `flush`，所以第二人的插入在源外键处等待时，第一人的插入已经完成但未提交。它的账号外键可持有行级 `KEY SHARE`，从而让角色更新所需的 `FOR UPDATE` 等待。

最后这段是原模型及顺序写入的解释：`pg_locks` 通常不直接列出已持有的行级 `KEY SHARE`。本测试把账号表的 `RowShareLock` 明确标为表模式，只用它作辅助证据，不冒充行模式。实际采集的是源事务→批次INSERT、批次事务→角色账号 `FOR UPDATE` 两条等待边，以及独立账号 `NOWAIT` 探针结果。不能仅凭表模式或超时就断言整条链已成立。

## 诊断后的清理与正常对照

链采集完成后，先取消本测试尚未完成的角色改权请求并收齐请求，确认数据库事务结束且全部 `Role`、权限、范围、分配及 `User` 原字段与版本完全保持。此时才释放源 `holder`，收齐原批次。

批次随后必须正常201，满足原 `normal_effect` 的完整两条新版本预期，旧计件、已审核来源、已锁工资和个税保持。取消是诊断清理，**不是成功撤权**；后面的201不作为“撤权后仍允许保存”的认证结果。本批不追加释放后竞态，也不修改原三项状态或业务断言。

如果请求提前结束、等待链不完整、探针异常、取消未收齐或原权限资料没回滚，就不能报告诊断成功。失败清理仍释放本次数据库持锁连接并收齐请求，原夹具再精确清理自己的合成资料，不清空原表。

## 输出与范围

公开行只使用 `PIECEWORK_RBAC_WAIT_CHAIN_DIAGNOSTIC` 和 `PIECEWORK_RBAC_WAIT_CHAIN_DIAGNOSTIC_CLEANUP`，输出操作、表名、连接编号及真假值。没有SQL全文、SQL绑定值、员工编号、金额、Cookie或口令。旧等待和业务断言失败由安全提示转出，避免展开原SQL或合成金额。

`original_permission_assertion_evaluated` 始终是 `False`。任何通过只表示本诊断的等待证据及清理正常；不是原权限测试、认证修复、原R17完整专项或正式验收通过。

| 原件保持 | SHA-256 |
| --- | --- |
| `apps/api/tests/test_piecework_tax_waiting_access.py` | `d39cd8f33a6a3459d23e93fd6a95fd35bc71cec15642ce7c0b3b887aaf97f9c8` |
| `apps/api/tests/test_hs02_sessions.py` | `84e9b27f05556cd59f4465323db4a0977a26a56b2fa64c63eb5d435a2594680c` |
| `apps/api/tests/test_payroll_transactions.py` | `12ec06a56d69e1075bdd6bec7e5b1b02dfbcf94191e64e2e529d4868c1bb5256` |
| `apps/api/app/api/piecework.py` | `2205a14b118a59d24534bf1ac336bc3c34dde1cb44f997d9396db28e90b88b57` |
| `apps/api/app/api/rbac.py` | `1252aa3a417c6e19768278b493ca4b8287d1e7b87d7d24edab3ff721ac94952b` |
| `apps/api/app/models/piecework.py` | `4fdd8377421789c1f4762abe0589eb1e9651c4a0d8208ec1e0b76cf002ad8be6` |

本地仅做语法树、依赖路径、变更范围和原件摘要检查，没有导入应用或执行测试。统一服务器执行时，原R17的648份来源和镜像保持，新只读挂载测试及其摘要另记，不拼作新来源完整验证。
