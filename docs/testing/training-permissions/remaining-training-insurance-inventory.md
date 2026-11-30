# 培训和社保剩余修改入口集中检查

本批只新增检查文件和本说明，不改应用，也不改正在服务器检查的来源。所有运行由主任务在服务器统一安排，本机没有构建、测试或服务。以下“准备好”不等于已通过；静态阅读发现的疑点不当作已确认问题。

## 已有检查与本批范围

培训管理共17个修改函数，逐项清点如下。这里只记录等待期间权限被收回这一项，不代表业务功能或模块验收全部完成。

| 函数 | 目前依据或本批处理 |
| --- | --- |
| `create_course` | 新建无外键；需要另一事务占用同一唯一编码的专门准备，待主任务评审，未覆盖 |
| `publish_course` | 原933a真实4项中对应正常通过、收权失败；最小修复0c893ff已合根3a67e03，候选重验中 |
| `update_course` | 原6项中正常通过、收权失败；7bc2e3c修复已合5eabae5；后续整合结果由主任务归档 |
| `delete_course` | 本批分别准备有计划时归档、无引用时删除，锁住课程记录 |
| `update_plan` | 同前批6项；后续整合结果由主任务归档 |
| `delete_plan` | 本批分别准备有报名时取消、无人报名时删除，锁住计划记录 |
| `update_question` | 本批准备修改题干，锁住题目记录 |
| `delete_question` | 本批准备停用题目，锁住题目记录 |
| `create_plan` | 本批准备新增计划，锁住课程；新增时的外键核对必须实际等待 |
| `publish_plan` | 本批准备发布草稿计划，锁住计划记录；不使用已发布的提前返回分支 |
| `enroll` | 原13项已真实复现、4bfd5d4修复；首批15190两设置各113专项通过，不据此称整个模块通过 |
| `record_result` | 同原13项及首批专项 |
| `create_question` | 本批准备新增有课程的题目，锁住课程，观察真实外键等待；无课程题目的新行特殊情形尚未覆盖 |
| `generate_paper_api` | 本批准备随机组卷，锁住课程，观察真实外键等待 |
| `create_paper_manual` | 本批准备手动建卷，锁住课程，观察真实外键等待 |
| `update_paper` | 本批准备改试卷标题，锁住试卷记录 |
| `set_plan_paper` | 本批新增挂接锁住计划，观察真实外键等待；已有挂接的换卷另做正常授权保存检查，见下文 |

社保管理5个修改函数也全部列出，`preview_month`只读，不纳入写入等待反例。

| 函数 | 目前依据或本批处理 |
| --- | --- |
| `create_policy` | 新建政策本身无外键；需占用同一编码和日期的专门并发准备，待主任务评审，未覆盖 |
| `update_policy` | 本批分为改政策名称、只改一项费率两条；分别锁住政策和费率记录，避免名称更新掩盖费率分支 |
| `delete_policy` | 本批准备删除没有参保引用的政策，锁住政策；有有效参保的拒绝分支无业务修改，不硬做等待漏洞 |
| `create_enrollment` | 本批准备新增参保，账号明确可维护、可看个人基数且范围为全公司；锁住员工，观察真实外键等待 |
| `close_enrollment` | 原933a真实4项中对应正常通过、收权失败；0c893ff已合3a67e03，候选重验中 |

## 集中等待检查：34项

新增 `apps/api/tests/test_training_insurance_remaining_waiting_access.py`。其中 `test_remaining_training_insurance_waiting_permission_change` 有17种操作，每种各设正常等待对照和等待时收回维护权限的反例，共34项：

```text
course_archive / course_delete / plan_create / plan_publish / plan_cancel / plan_delete
question_create / question_update / question_disable
paper_generate / paper_manual / paper_update / plan_paper_create
insurance_policy_update / insurance_rate_update / insurance_policy_delete / insurance_enrollment_create
```

每项均正常登录，没有覆盖或模拟认证。必须通过数据库实际等待信息确认请求正被独立事务阻塞，然后才收回相应维护权限，保留查看权限。没有实际等待就报准备失败，不能据此称权限漏洞。正常对照应返回200或新增的201，且实际保存预期内容；收权后应401，全部原记录及时间戳保持，也不增加新业务记录。

对照逐字段核对课程、计划、课程关联、报名、题库、试卷、试卷挂接、政策、费率、参保和合成员工。正常新增必须只增加对应记录及必要关联，删除只减少目标及应随政策删除的费率；其他原内容保持。所有资料均由隔离夹具单独生成，原账号配置只通过正常测试接口调整，不输出员工内容或口令。

只改个人缴费比例的对照使用配齐六险种的合成政策，避免把无效资料被拒绝误判为权限保护；新增参保不调用工资或缴费试算。课程已有计划、计划已有报名各自使用单独合成记录，正常删除不会破坏父夹具。

## 已有挂接换卷：1项独立业务检查

`test_authorized_existing_plan_paper_replacement_is_persisted` 不收权，也不增加人为锁等待。正常维护账号把已有挂接从第一份试卷改到第二份，检查保存响应、正常查看接口和数据库关联都采用第二份，其他记录保持。

静态发现 `set_plan_paper` 的已有挂接分支通过返回的 `ExamPaper` 设置 `paper_id`，可能没有修改真正的 `PlanExamPaper`。本项只用于服务器实际确认是否保存，当前仍是疑点，不能混作权限反例或预报已确认业务问题。

## 服务器依赖、运行与记录

建议在原933a不可变镜像、主任务已核对的隔离数据库和登录配置上只读挂载新文件，不改变原598来源，也不重启原完整检查。使用原命令环境，将pytest选择改为：

```text
python -m pytest /app/tests/test_training_insurance_remaining_waiting_access.py -q -s -p no:cacheprovider
```

如分开执行，节点为：

```text
/app/tests/test_training_insurance_remaining_waiting_access.py::test_remaining_training_insurance_waiting_permission_change
/app/tests/test_training_insurance_remaining_waiting_access.py::test_authorized_existing_plan_paper_replacement_is_persisted
```

依赖完整原应用、数据库迁移、登录/Redis测试配置和测试公共准备，以及以下原测试模块：

- `tests/test_hs02_sessions.py` 的 `accounts`，会核对隔离数据库，使用真实登录；
- `tests/test_training_write_access.py` 的 `training_writer`、`wait_for_holder`，原13项文件不改；
- `tests/test_training_publish_insurance_waiting_access.py` 的 `insurance_operator`，原4项文件不改；
- `tests/rbac_client.py` 的 `patch_role` 及其原有依赖。

输出证明标记分别为 `REMAINING_TRAINING_INSURANCE_WAIT_ACCESS` 和 `AUTHORIZED_PLAN_PAPER_REPLACEMENT`，只含操作名、收权类型、状态和资料是否保持。原始输出、退出码、准备错误与实际业务失败应分别保留；不能把收集报告的成功退出当作业务检查通过。

当前状态：`PREPARED_NOT_RUN`。本机只做静态阅读和差异检查。两类无外键新建及无课程题目、已有挂接的真实收权并发、题目改所属课程等其他参数组合仍未完成，不用本批35项准备代替它们；未来若需要新增等待保护，先明确真实阻塞位置，避免只在等待前检查一次或加入空登录版本放行。
