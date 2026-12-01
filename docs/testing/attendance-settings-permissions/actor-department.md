# 经办正常调部门后的人员范围补验

本项来自主任务指定的待核对点。`deps.load_employee_context` 使用 `db.get(Employee, id)`，但仅凭这一行不能认定真实请求一定保留旧ORM对象，也不能认定已经越权。当前不改共享核心、培训、人事或其他生产模块，不改 `sample/requests_sample/completion` 三个正在整理的基础夹具。

## 真实业务路径与新4项

正常管理员通过 `/hr/employees/{employee_id}/lifecycle` 发起 `action=transfer`、新部门及生效日期。原路径改员工部门，追加 `LifecycleEvent` 和 `TransferRecord`；角色设置没有变化。准备4项：培训代报名、培训成绩维护，各有不调动的正常等待对照，以及等待时把经办本人从A调到B的对照。

复用独立 `accounts` 和 `training_writer` 的三名合成员工：经办与目标都在A，但目标是A的另一员工；B另有原合成员工。先通过正常角色接口配置真实本部门角色并重新登录，正常列表须仅出现A的已有报名，不能混入B。代报名锁住目标员工；成绩维护锁住目标报名。观察实际数据库等待后，再由正常管理员调动经办本人，核对只改其部门及更新时间、恰好追加一条任职事件和一条调动流水，原目标及已有流水保持。

放锁前必须确认原Cookie仍可正常读取 `/auth/me`，Cookie和用户登录版本均未改变。若调动实际使登录失效，应按准备前提不符记录，不能用401替代本次人员范围判断。正常等待应201/200，且只新增目标报名或改目标成绩；调到B后应404，A的原报名、成绩及全部已核对业务资料保持。全程不用Principal模拟、不注入或人为保留ORM对象、不改角色版本，也不为强造缓存而覆盖内部函数。

新增文件 `apps/api/tests/test_training_actor_department_waiting_access.py`，节点 `test_training_uses_current_actor_department_after_target_wait`。证明标记 `TRAINING_CURRENT_ACTOR_DEPARTMENT`，只输出操作、场景、状态、原Cookie/版本前提及培训记录是否保持，不输出Cookie、员工内容或口令。

新增两类调动流水按本次唯一原因筛出ID，再按ID、员工和同一原因精确删除；不是按员工清空历史。原培训夹具最后只清理它自己建立的员工/部门/课程/报名。正常调动的员工字段变化属于本场景预期，不把它误算成被拒绝的培训请求改变了业务。

## 运行与限定

由主任务选定培训两个入口仍采用原保护链的服务器不可变镜像，单独只读挂载：

```text
python -m pytest /app/tests/test_training_actor_department_waiting_access.py -q -s -p no:cacheprovider
```

依赖原隔离数据库/Redis配置、`test_hs02_sessions.accounts`、`test_training_write_access.training_writer/login_role/wait_for_holder`、`rbac_client` 及其公共依赖；原文件不改，没有本地运行。状态 `PREPARED_NOT_RUN`，此时没有漏洞或通过结论。

如果真实结果复现，再独立评估读取本人ID/部门的标量值，避免刷新ORM对象覆盖同事务还没送入数据库的业务字段；还须另证这类待写内容保持。若真实4项均通过，按原调用链的实际结果归档，不为符合静态猜测追加认证旁路或内部伪造条件。

## 2026-12-01 旧来源实际4项通过

主任务完成服务器旧945/602原来源2510检查，仅development设置，4项全部通过。两项正常等待对照实际201/200；两项正常管理员调动后，原Cookie仍有效、登录版本保持，而A另一员工的原请求404、培训资料保留。日志SHA-256 `59e2c8547466cc7bdaebaaa518fcc85e161e99d51595f602e1a397158038a7c3`。真实结果没有确认缓存漏洞，因此不改 `deps` 或其他共享核心，也不人为强留ORM对象追加条件。

此结论仅属于该原来源、该设置和这两个真实入口场景。尚需候选两配置整合，不表示所有scope已通过，也不与P2考勤设置首轮26项准备错误混算。原4项文件不改，继续保留独立来源和原始证据。
