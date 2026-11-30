# 培训发布和结束参保的等待收权检查准备

本批不改变正在服务器完整检查的5eabae5整合来源及933a镜像，也不修改任何现有应用或已受测测试文件。不在本机执行测试，不自行启动服务器或Safari操作。

## 静态核对结果及所选小批

已继续阅读剩余培训管理写入：课程/计划发布与删除、课程/计划新建、题目新增/修改/停用、试卷生成/手动创建/编辑和关联计划。除前批已修的课程及计划修改、代报名、成绩记录外，以上路径目前未见业务等待结束后的登录复核。它们的等待条件不完全相同，新建可能等待引用或唯一约束，不能只凭代码列表就认定已复现漏洞。

社保结束参保先检查维护许可及人员范围，随后更新结束日期并提交，也未见等待后复核。已有社保字段隐藏及人员范围测试没有观察这一真实锁等待过程，不能替代等待时收权检查。

本批只选择能明确通过另一事务锁住目标行的两条：

- 培训课程发布：独立的新草稿课程，锁住该课程后执行发布，避免“已发布”的不重复处理提前返回。
- 社保结束参保：独立的有效参保记录，结束日期原本为空；账号明确授予社保维护和个人基数显示许可，先确保正常可执行，不新增字段权限口径。

## 新增检查和预期

`apps/api/tests/test_training_publish_insurance_waiting_access.py` 共4项：

- `test_publish_and_insurance_close_waiting_permission_change[none-course_publish]`
- `test_publish_and_insurance_close_waiting_permission_change[permission-course_publish]`
- `test_publish_and_insurance_close_waiting_permission_change[none-insurance_close]`
- `test_publish_and_insurance_close_waiting_permission_change[permission-insurance_close]`

使用正常账号登录及独立数据库事务。必须观察请求被持有目标记录的事务阻塞，随后才收回维护权限；正常对照预期200，只改发布状态或参保结束日期及更新时间，其他课程、政策、参保和员工字段保留。收权预期401，所有原字段与时间戳不变。输出仅包含操作类型、是否收权、响应状态和原资料是否保持，没有业务内容或口令。

依赖已有 `test_hs02_sessions.accounts`、`test_training_write_access.training_writer/wait_for_holder`、`rbac_client.patch_role`。夹具只建立课程、合成员工、政策和参保记录，不调用工资、社保试算或考勤计算，不要求保险费率生成工资。结束参保操作不涉及任何正式工资。

建议服务器在同一933a整合镜像上，把新测试文件独立只读挂载到原测试目录；已有依赖文件保持不变。例如在原隔离环境测试命令中，仅将pytest文件选择为：

```text
python -m pytest /app/tests/test_training_publish_insurance_waiting_access.py -q -p no:cacheprovider
```

当前状态 `PREPARED_NOT_RUN`。尚无原版本实证，不提交生产修复；本批结果也不代表全部培训、社保或系统权限验收。已有13项、6项等待反例及汇总补验来源均保持。
