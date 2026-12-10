# 培训学习、培训考试及绩效的 23 个入口权限证据

## 核对范围

按 `94ed92bc` 至 `fba37dfe` 的静态路由增量核对，其中培训学习 17 项、考试 2 项、绩效 4 项。本次只读核对候选 `6f2ef474` 的入口、测试源码和历史回执。三份入口文件在 `fba37dfe`、`fab85d11` 和核对候选一致。13 项有服务器回执对应的普通角色成功请求，其中 6 项有部门培训角色成功读取或办理，5 项有普通员工成功请求（含按报名下载），2 项有普通绩效录入人成功请求。历史浏览器另有课件链接新增和培训只读查看。各项当前仍缺的角色、范围和回读见下表。[路由增量](route-delta-fba37dfe.json)

## 历史服务器证据

| 标记 | 原受测版本与覆盖 |
| --- | --- |
| A | `fab85d11` 部门培训，两种设置各 1 项 `PASS`。回执明列部门角色用例，实际用例、三份入口及直接相关测试夹具文件与核对候选一致。部门只读和部门维护由同一合成员工账号换权限后分别登录。最后的“独立登录”是部门培训管理员同账号的新会话。范围外报名及计划由既有的另一个超级管理员会话读取。 [服务器回执](training-learning-department-role-fab85d11.json) · [账号登录](../../../apps/api/tests/test_hs02_sessions.py#L48) · [培训角色登录](../../../apps/api/tests/test_training_write_access.py#L50) |
| B | `5c386b4c` 培训学习，两种设置各 15 项 `PASS`。后续 `0568d8f6` 及 `659a2b49` 两份服务器回执也明列培训学习用例，前者对应的培训学习入口和用例与核对候选一致。后台的普通员工是本人范围、仅有 `portal:access` 的合成账号，管理侧正向多数由超级管理员办理。 [学习回执](../training-learning/api-targeted.json) · [课件回执](../training-course-files/api.json) · [后续整合回执](../commercial-coverage/api.json) · [账号夹具](../../../apps/api/tests/test_training_learning.py#L26) |
| C | `0568d8f6` 课件专项两种设置各 16 项 `PASS`，包含文件上传、取回、更名、撤下和多课程报名下载。历史 `388440e7` 的 Safari 记录补充培训管理员添加链接、培训只读账号查看原文件及新增链接，页面未提供添加或撤下操作。公开浏览器说明没有逐请求回执或 `is_super` 断言。 [后台回执](../training-course-files/api.json) · [课件与 Safari 记录](../training-course-files/README.md) |
| D | `bc868c30` 考试专项两种设置各 53 项 `PASS`，明列个人补考用例，后续 `5c386b4c` 和 `0568d8f6` 回执也列出同一文件。考试入口、辅助函数所在文件和相关测试文件在 `bc868c30` 与核对候选一致。首轮 52 通过、1 未通过，已保留。 [首轮回执](../training-exam-policy/api-first.json) · [复验回执](../training-exam-policy/api.json) |
| E | `28148672` 两种设置各 43 项 `PASS`，明列绩效考核期及成绩用例。绩效入口、计算服务及绩效用例与核对候选一致。引用的培训账号夹具未变，课件新增用例发生在原回执以后。 [整合回执](../single-site-cleanup/api-check.json) |

## 逐入口核对

下表地址均省略 `/api/v1`。普通员工使用员工中心权限，培训只读指有 `training:read` 且没有维护权限的普通角色。两者的对照单独记录。

### 培训学习与签到、发证

| 入口 | 普通角色、只读与人员范围实测 | 独立回读与剩余缺口 |
| --- | --- | --- |
| `GET /my/training/learning` | B 普通员工从同计划两份报名中只收到自己的报名，分配前后核对本人报名和任务。 | 由同一普通员工会话前后请求。待补另一有报名员工各自登录和缺员工中心许可或未绑档案的直接对照。 [列表断言](../../../apps/api/tests/test_training_learning.py#L90) |
| `GET /my/training/learning/{enrollment_id}` | B 普通员工看到本人课件、学习和证书结果，指定同计划另一人的报名返回 `404`。 | 已有超级管理员会话核对同一证书编号。待补第二名员工登录各自查看、缺员工中心许可或未绑档案对照。 [详情和范围](../../../apps/api/tests/test_training_learning.py#L99) · [证书编号](../../../apps/api/tests/test_training_learning.py#L257) |
| `POST /my/training/learning/{enrollment_id}/records` | B 普通员工申报本人学时，重复内容读回同一记录，改同日内容 `409`、未来日期 `422`，退回后可重提。 | 数据库读取复核前的绩效事实和最终生效分钟；缺越界代报、无员工中心权限，并在拒绝后由另一账号立即核对原申报行数、状态和有效分钟。 [申报和复核](../../../apps/api/tests/test_training_learning.py#L111) |
| `POST /my/training/learning/{enrollment_id}/check-in` | B 普通员工在允许时段签到；同计划他人报名 `404`、本人窗口结束 `409`。重复本人签到仍返回同一证书。 | 成功后数据库确认只签发一份本人证书。缺拒绝后由另一账号即时查外部报名或过期报名的签到和证书，缺无员工中心许可的直接对照。 [本人及他人签到](../../../apps/api/tests/test_training_learning.py#L199) |
| `GET /training/enrollments/{enrollment_id}/learning` | A 培训只读普通账号可读本部门同事且看见初始任务为空，部门外返回 `404`。B 只有员工中心权限的普通员工直接请求管理详情 `403`。 | A 部门维护人新会话也读回本部门完成结果。待补培训只读角色在结果已存在时查看记录、签到和证书，及两部门各自普通账号对照。 [培训只读](../../../apps/api/tests/test_training_learning_real_role.py#L55) · [新会话](../../../apps/api/tests/test_training_learning_real_role.py#L99) |
| `PUT /training/enrollments/{enrollment_id}/learning` | A 部门维护人给本部门同事分配任务成功，培训只读同部门 `403`、部门维护人给外部门分配 `404`。B 另有同任务重复及变更冲突。 | 培训只读拒绝后由既有超级管理员会话立即确认仍无任务。外部门登记在全部操作前后由既有超级管理员会话比对。成功后部门原办理账号重新登录读取随后完成的任务，数据库核对任务完成人。待补另一授权账号新登录即时回读部门外拒绝。 [部门分配](../../../apps/api/tests/test_training_learning_real_role.py#L49) · [回读](../../../apps/api/tests/test_training_learning_real_role.py#L99) |
| `POST /training/enrollments/{enrollment_id}/learning/records/{record_id}/review` | A 部门维护人正常确认本部门记录为 20 分钟。外部门报名配本部门记录 ID 返回 `404`；B 仅有员工中心权限的普通员工复核被拒 `403`。 | 拒绝后既有超级管理员会话立即读回本部门待复核；成功后原办理账号新会话及数据库核对结果和复核人。缺培训只读 `403`、外部门真实待复核记录与其所属报名配对的拒绝，以及独立授权账号回读同一外部记录。 [部门复核](../../../apps/api/tests/test_training_learning_real_role.py#L69) · [员工中心拒绝](../../../apps/api/tests/test_training_learning.py#L126) |
| `POST /training/enrollments/{enrollment_id}/learning/complete` | A 部门维护人补登前 `409`，补登后完成本部门学习，外部门报名 `404`。 | 原办理账号新会话读回完成时间；数据库核对操作人，既有超级管理员会话比对外部详情。外部初始样本无实际任务。待补培训只读拒绝、有可完成任务的外部报名及另一账号即时回读任务和证书。 [部门完成](../../../apps/api/tests/test_training_learning_real_role.py#L88) |
| `POST /training/enrollments/{enrollment_id}/learning/check-in-correction` | A 部门维护人补登本部门并返回原因，外部门报名 `404`。B 超级管理员另测窗口未结束 `409` 和空原因 `422`。 | 部门原办理账号新会话回读补登原因，既有超级管理员会话比对外部详情。缺培训只读对照和由另一授权账号新登录即时核对外部签到、证书。 [部门补登](../../../apps/api/tests/test_training_learning_real_role.py#L62) · [时间与原因](../../../apps/api/tests/test_training_learning.py#L228) |
| `GET /training/plans/{plan_id}/learning-policy` | A 部门维护人读到现有计划，`can_configure=false`。计划级读取按培训查看许可，字段没有员工名单。 | 既有超级管理员会话读回原设置。缺只含 `training:read` 的普通账号直接读取并核对字段及 `can_configure=false`，及只有员工中心权限的直接读取对照。 [部门可看不可配置](../../../apps/api/tests/test_training_learning_real_role.py#L49) · [权限实现](../../../apps/api/app/api/training_learning.py#L338) |
| `PUT /training/plans/{plan_id}/learning-policy` | A 部门维护人 `403`；B 只有员工中心权限的普通员工 `403`，超级管理员正常保存签到和发证设置。 | A 既有超级管理员会话作修改前后全响应对照。缺有全公司范围的普通培训管理员成功、培训只读拒绝，以及另一授权账号新登录比对拒绝后的设置、签到及证书。 [部门拒绝](../../../apps/api/tests/test_training_learning_real_role.py#L62) · [保存与发证](../../../apps/api/tests/test_training_learning.py#L199) |

### 课程课件

管理侧课件是课程级资源。后台实现对查询、维护分别检查培训查看和维护权限。员工直接下载时按本人报名和课程关联判断。应先按产品授权配置核对课程级管理权限，再决定各部门课件角色对照所需的预期。 [课件接口](../../../apps/api/app/api/training_learning.py#L425) · [课件下载接口](../../../apps/api/app/api/training_learning.py#L501)

| 入口 | 普通角色、只读与人员范围实测 | 独立回读与剩余缺口 |
| --- | --- | --- |
| `GET /training/courses/{course_id}/learning-resources` | C 后台以超级管理员验证撤下后列表为空。历史 Safari 中培训只读账号可看原文件和新增链接。 | 历史浏览器用了另一账号查看，后台缺培训只读查询有内容列表、撤下前后及只有员工中心权限直接查询该管理入口的断言。 [列表回读](../../../apps/api/tests/test_training_learning.py#L319) |
| `POST /training/courses/{course_id}/learning-resources` | B 超级管理员新增链接成功，只具员工中心权限的普通员工直接新增 `403`。C 历史 Safari 记录培训管理员实际新增，培训只读只见查看操作。 | 成功后另一员工会话及历史培训只读账号能看见链接。缺服务器普通培训管理员成功、培训只读直接请求 `403`、拒绝后立即重新登录核对原列表。 [后台新增及员工回读](../../../apps/api/tests/test_training_learning.py#L90) |
| `POST /training/courses/{course_id}/learning-resources/files` | C 超级管理员可上传，重复同文件返回同一记录，空文件 `422`；只有员工中心权限的普通员工上传 `403`。 | 成功后已有普通员工会话读取条目并下载原字节；非法上传之后随即由超管准备有效资料。缺普通培训管理员上传、培训只读直接上传拒绝及另一账号即时核对列表和文件。 [上传和原件](../../../apps/api/tests/test_training_learning.py#L301) |
| `GET /training/courses/{course_id}/learning-resources/{resource_id}/file` | C 普通已报名员工下载原字节，取消报名后 `404`；另一门课程加入已报名计划才可下载，移出又 `404`。超级管理员可下载，撤下后也 `404`。 | 已有员工会话按报名变化实际下载；历史只读浏览器看到了文件入口。缺培训只读直接下载并比对原字节、无权限账号以及未报名的另一普通员工用各自账号对照。 [文件权限](../../../apps/api/tests/test_training_learning.py#L313) · [多课程](../../../apps/api/tests/test_training_learning.py#L337) |
| `PATCH /training/courses/{course_id}/learning-resources/{resource_id}` | C 超级管理员更名成功，只有员工中心权限的普通员工更名 `403`。 | 更名成功由原写入会话的响应确认；缺获授权普通培训管理员成功、培训只读直接更名拒绝，以及另一账号即时读回标题、文件名与字节。 [更名](../../../apps/api/tests/test_training_learning.py#L319) |
| `DELETE /training/courses/{course_id}/learning-resources/{resource_id}` | C 超级管理员撤下 `204`，只有员工中心权限的普通员工撤下 `403`。 | 成功后既有超级管理员会话确认链接停用、列表为空，数据库读取原字节和撤下时间。缺普通培训管理员撤下、只读直接撤下拒绝，以及另一账号即时回读原列表和文件仍可用。 [撤下及保留原件](../../../apps/api/tests/test_training_learning.py#L319) |

### 考试与个人补考

| 入口 | 普通角色、只读与人员范围实测 | 独立回读与剩余缺口 |
| --- | --- | --- |
| `GET /training/enrollments/{enrollment_id}/exam-history` | D 超级管理员读到成绩、及格线和保留的原历史。仅培训查看且仅本人范围的普通账号读他人报名，断言接受 `403` 或 `404`。 | 已有独立员工会话正常交卷并读取本人考试，超级管理员核对补考后的旧历史。缺培训只读查看本人或负责员工的成功，以及将有效只读许可和仅越过人员范围分开断言。 [成绩历史和岗位拒绝](../../../apps/api/tests/test_training_personal_exam_retry.py#L16) |
| `POST /training/enrollments/{enrollment_id}/exam-retry` | D 仅培训查看的普通账号请求 `403`；超级管理员登记成功、重试只增加一次，已通过后再次登记 `409`。 | 受惠员工用了另一个实际普通账号的既有会话看到补考增加一次并成功交卷。缺部门内普通维护成功、部门外有维护许可被拒、只读拒绝后立即由另一授权账号重新登录核对原次数、原成绩与补考登记。 [拒绝及员工回读](../../../apps/api/tests/test_training_personal_exam_retry.py#L30) · [另一个员工登录](../../../apps/api/tests/test_employee_training_flow_real_get_matrix.py#L109) |

### 绩效考核期和成绩

| 入口 | 普通角色、只读与人员范围实测 | 独立回读与剩余缺口 |
| --- | --- | --- |
| `GET /performance/periods` | E 只有员工中心权限的普通员工读列表 `403`。本入口缺带 `performance:read` 的普通账号读到实际期次。 | 缺只读和录入角色分别查到既有考核期及权重。考核期列表返回期次配置，人员范围在结果入口另有检查。 [列表拒绝](../../../apps/api/tests/test_performance_period_scores.py#L16) · [列表实现](../../../apps/api/app/api/performance.py#L59) |
| `POST /performance/periods` | E 超级管理员建考核期 `201`、非法权重 `422`；普通录入人有查看和录入许可，缺配置许可而得 `403`。 | 普通录入人用刚登录的独立会话读取已建考核期的结果页；缺有配置及查看许可的普通账号成功、仅查看对照，以及拒绝后即时由另一账号核对考核期总数和旧权重。 [创建和拒绝](../../../apps/api/tests/test_performance_period_scores.py#L16) |
| `POST /performance/periods/{period_id}/scores` | E 普通绩效录入人以本人范围录入本人 `200`；本人和他人混合批次 `404`、过期版本 `409`，最后按新版本成功更改。 | 原录入会话在范围拒绝后读回本人版本仍为 0，最后数据库读取仅两次实际成功的分数 85、90。缺仅查看角色 `403`，部门内同事成功和外部门拒绝，以及另一获授权账号在拒绝后即时核对批内所有人员的旧成绩、版本和历史。 [整批与版本断言](../../../apps/api/tests/test_performance_period_scores.py#L29) |
| `GET /performance/periods/{period_id}/results` | E 普通绩效录入人读本人结果和版本，搜索他人工号结果为空，分别读取分配前后及更改分数后的结果。 | 用已有录入会话回读，并以数据库分数历史对照。缺仅有绩效查看权限成功、部门人数与结果过滤、没有绩效查看权限直接读取此入口，以及不同普通账号各自权限对照。 [角色范围与分数回读](../../../apps/api/tests/test_performance_period_scores.py#L29) |

## 后续验收

先补获授权普通角色在计划配置、课件维护及下载、考试管理和绩效期次管理的正向请求，再补各管理写入入口的只读角色和范围拒绝。对保存被拒的项目，用另一个获授权账号新登录，立即复查原记录、版本、相关证书或审批待办（若该操作涉及）。本文件只引用已有历史结果，候选的同版复验、正式发布和业务验收仍需相应证据。
