# 旧R17等待链诊断R2：取消具体SQL并确认事务结束

状态：`PREPARED`。只新增诊断文件和本说明，没有修改生产、原15项权限检查、actor检查或R1原件，没有运行本地或服务器测试。基座为 `6423bbe6af17d369cb8bee55816036ee5f818fae`。

## 保留R1原结果及人工清理记录

主负责人已确认，R1收齐了正常对照及权限样本的四条公开证明，真实存在源版本→计件批次→角色账号更新三连接等待链。R1在外层 `asyncio.cancel()` 后，角色数据库连接201仍处于 `idle in transaction`，持有角色全局门；即使当时查询可见账号字段相同，也不能证明事务已回滚。

后来仅对已经确认的诊断临时库及该连接精确结束遗留事务，原运行才收尾为2项、终态0。原报告的 `PASS` 不改，并保留 `OBSERVED_WITH_CLEANUP_INTERVENTION`、原证明及人工干预记录；它不等于自动清理通过。这是ASGI诊断取消方式没有完整结束数据库事务，不能据此推成生产漏洞。

## R2只改诊断清理

新增文件：`apps/api/tests/diagnostics/piecework_rbac_wait_chain_probe_r2.py`。

仍是原两项：`none` 正常对照和 `permission` 三连接链。原真实账号、两人批次、第二版本外键等待、经办行 `NOWAIT` 探针、源观察断言及正常201的完整两条版本预期均保持，不增加释放后竞态。

清理顺序改为：

1. 用本测试独立数据库观察连接重新验证：指定 `role_pid` 仍是当前隔离库的原角色请求，正在执行 `User ... FOR UPDATE`，直接等待已观察的批次；同一批次仍在第二版本 `INSERT` 等同一源持锁者。`pg_locks` 事务ID等待边也必须对应。
2. 在上述限定条件仍成立的同一个 `SELECT` 中调用 `pg_cancel_backend(role_pid)`，只取消这条在途SQL。没有外层Task取消，没有结束数据库连接或改生产事务代码。
3. 以 `asyncio.shield` 收齐原角色请求，要求异常链含 `57014`、请求已结束且外层Task没有被取消；异常只提取状态，不输出SQL或绑定值。请求超时不通过取消外层Task冒充清理成功。
4. 继续从数据库确认原角色后端事务已结束（按PID及 `backend_start` 核对，事务起点和事务ID不能仍在），该PID已没有advisory锁和事务ID锁。数据库连接已经关闭也可满足原事务消失。单凭HTTP请求结束或可见字段相同均不足。
5. 再确认全部 `Role`、权限、范围、分配及 `User` 字段和版本保持，同时源持锁事务仍在、批次仍没结束。只有这些都完成，才释放源 `holder`，收齐批次并沿用原正常201、精确两条新版本和工资税费保护断言。

取消的是诊断用尚未完成的改权SQL，不是成功撤权。R2即使通过，也只说明诊断证据和本次自动清理成立，不改变原权限断言或原R17专项结论。

## 只在旧镜像显式执行

这是原R17镜像专属复现探针：`sha256:57694059354eb1746dd3506f85730d0d0ad85fb834c6f6e21b66ea3186727fb2`、648份来源。由主负责人统一只读挂载新文件，在服务器显式执行：

```sh
pytest -q -s tests/diagnostics/piecework_rbac_wait_chain_probe_r2.py
```

文件名既不以 `test_` 开头，也不以 `_test.py` 结尾，常规全套不应要求修复后继续存在旧阻塞链。没有删除或放松任何权限回归：原15项、actor检查和最终整合完整仍需正常运行。

R2必须取得自己的两项实际终态及清理结果，不能借R1终态或当前R18专项替代。若准确匹配失效、取消没有生效、没有57014异常退出、事务或锁仍在，就不能称自动清理通过；也不会用 `pg_terminate_backend` 隐藏这个问题。

## 输出及原件

证明行使用 `PIECEWORK_RBAC_WAIT_CHAIN_DIAGNOSTIC_R2`、`PIECEWORK_RBAC_WAIT_CHAIN_SQL_CLEANUP_R2` 和 `PIECEWORK_RBAC_WAIT_CHAIN_DIAGNOSTIC_CLEANUP_R2`。仅输出表名、操作、真假值和连接号；不输出SQL全文、绑定值、员工、金额或口令。新增SQL清理证明必须出现在源记录释放之前，包含取消请求、57014、请求收齐、外层未取消、事务结束、锁释放及账号字段保持的独立真假值。

| 原件保持 | SHA-256 |
| --- | --- |
| R1 `apps/api/tests/diagnostics/piecework_rbac_wait_chain_probe.py` | `fbc443b8cf5c0aee46e50d27c4fb0a005d05b1a18adbe78225c864a3c3466b86` |
| 原15项 `apps/api/tests/test_piecework_tax_waiting_access.py` | `d39cd8f33a6a3459d23e93fd6a95fd35bc71cec15642ce7c0b3b887aaf97f9c8` |

本地只核对工作区、语法树、依赖、发现规则及原件一致性，不导入应用或执行测试。实际旧镜像运行、原始日志和公开清理结果由主负责人另行归档。
