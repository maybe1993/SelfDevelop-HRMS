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

## 2026-12-01 原版本实证及本次限定修复

主任务在服务器原94540be/602来源完成35项，24765报告收集终态0、实际pytest退出1：17个正常对照全部通过，17个收权反例全部失败，换卷保存检查也失败，没有准备错误。17条等待证明均显示返回200或201且 `original_records_unchanged=false`；换卷保存返回200，但正常查看和实际关联记录均没有换到第二份。原来源保持，原日志SHA-256为 `ee99a0ea74a3a0848e08d182361ead7fc57a5250ff117e686a398ef3228726c2`。这是已复现问题；收集报告退出0不是应用通过。

本次只改本批已复现的14个业务函数及两个文件内的收尾函数，原35项文件及断言保持：

- `training.py`：`delete_course`、`delete_plan`、`update_question`、`delete_question`、`create_plan`、`publish_plan`、`create_question`、`generate_paper_api`、`create_paper_manual`、`update_paper`、`set_plan_paper`；
- `insurance.py`：`update_policy`、`delete_policy`、`create_enrollment`。

培训文件内的 `_commit_training_write` 只负责“将全部变更送入数据库并等待完成、无条件复核当前登录、提交”。社保 `_check_insurance_write` 完成前两步；新建参保之后再核对个人基数显示和当前人员范围，最后提交。全部待写内容在最终登录复核前完成，之后不再改变业务字段；登录失效时请求依赖 `get_session` 的异常回滚撤回所有本次临时变更，没有外部发送或其他副作用。没有按空登录版本放行，也没有全系统认证改造。

这比只在最初读一条业务记录时复核更能照顾参数分支：多课程计划先新增主记录，再写全部课程关联；改题目所属课程时会核对新的课程引用；首次挂接和已有挂接换卷会分别新增或修改关联；只改费率可能完全不更新政策主行；删除会继续处理应随之删除的关联。这些实际写入、引用核对和删除等待均发生在最终登录复核之前。此处是静态核对的处理顺序，具体参数组合的服务器补验仍需另记，不能将35项推算为所有分支已实测。

换卷另外改为读取并更新真正的 `PlanExamPaper` 关联，不再给返回的 `ExamPaper` 临时对象设置不入库的 `paper_id`；原试卷、题目及原接口参数和返回保持。没有将员工自助报名、考试提交接入管理维护收尾，也没有改变前批已实测的代报名、成绩维护、课程/计划更新、课程发布、参保结束等锁顺序。

已静态搜索旧测试调用：现有 `test_hs01_training.training_sample` 已在自己的人员范围夹具中显式模拟培训模块 `current_login`；`test_hs01_extension.test_positive_write_and_assigned_todo_remain_available` 已只在该正向范围用例中模拟社保模块登录。其他旧社保新建范围反例在人员范围核对时即拒绝，真实显示权限检查使用正常登录。本次不新增任何认证模拟、不改旧夹具；新增35项继续使用真实账号、真实登录及真实锁等待。

建议在新整合候选重验原35项，以及原13项、课程/计划/合同6项、发布/参保结束4项、汇总2项和旧培训/人员范围/社保显示/角色及登录检查。当前修复状态为 `PENDING_SERVER_VERIFICATION`，不是模块或正式发布验收；两类无外键新建仍待独立实证，未借此扩大生产修改范围。
