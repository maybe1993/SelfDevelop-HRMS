# 课程和社保政策新建的特殊并发检查准备

前批35项已经在服务器实际确认，修复另由 `c7ca9bc` 提交。本批只补两条当时尚未覆盖的无外键新建入口，不改应用：`training.py::create_course` 和 `insurance.py::create_policy`。

## 为什么单独准备

两条入口都先查询是否重复，再新增主记录。本身没有可直接提前锁住的已存在目标或外键父记录，不能拿普通行锁样本充数。本批让另一独立事务先插入相同的课程编码，或相同的政策编码和生效日期，但暂不提交。正常读取看不到这份未提交记录，真正执行相同唯一值新增时会等待该事务。观察到数据库真实等待后，再收回维护许可，最后将占用事务回滚，让有效请求可以继续创建。

这样正常对照应真实创建，而不是被唯一冲突拒绝。权限被收回的请求应401，不能留下课程、政策或部分费率。本检查不使用人为延时来假装阻塞，不覆盖认证，也不触碰原账号或正式资料。

## 新检查、预期及依赖

新增文件 `apps/api/tests/test_training_insurance_unique_waiting_access.py`，节点为 `test_no_foreign_key_create_rechecks_login_after_unique_wait`：课程新建、政策新建各有正常等待和收权等待，共4项。

- 正常201：课程全部申报内容保存，或政策及六险种费率完整保存；原合成课程、计划、报名和员工字段保持。
- 收权401：相同唯一值下没有新课程、政策或费率，原合成资料保持。
- 若没有实际数据库等待，按准备失败记录，不称权限漏洞。

依赖与原35项相同的隔离数据库、Redis和真实登录配置；使用 `test_hs02_sessions.accounts`、`test_training_write_access.training_writer/wait_for_holder`、原4项文件的 `test_training_publish_insurance_waiting_access.insurance_operator`、`rbac_client.patch_role` 及它们已有依赖。原文件均不改。本批证明标记为 `NO_FK_CREATE_UNIQUE_WAIT_ACCESS`，仅输出操作、是否收权、状态、原资料是否保持及新增数量，没有业务内容或口令。

建议主任务在未改这两个函数的原不可变镜像上，将新文件单独只读挂载后统一运行：

```text
python -m pytest /app/tests/test_training_insurance_unique_waiting_access.py -q -s -p no:cacheprovider
```

当前为 `PREPARED_NOT_RUN`，本机只做静态检查。原35项、13项、6项、4项及汇总文件保持。不把这4项准备算为通过，也不据此称培训、社保或系统完整验收；无课程题目、其他参数组合和员工自助入口有各自边界，仍须区分。
