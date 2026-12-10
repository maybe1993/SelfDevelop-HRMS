# 借调与考勤周期确认权限证据

## 版本和取证范围

静态清单以 `94ed92bc` 为基准，在 `fba37dfe` 新增的 82 个入口中，这两个模块共有 16 个。本次从本地保存的服务器回执和对应提交的测试代码核对，使用 Git 提交中的文件定位断言。候选工作树为 `6ea9d1f8`，两个接口文件和对应测试文件与 `fba37dfe` 一致。本次未启动服务器作业或本机测试。现有候选记录记载 `fba37dfe` 完整作业在最后一次记录中为 `RUNNING`，以下实测均按原受测版本引用。[静态清单](route-delta-fba37dfe.json) · [候选记录](../server-candidate-check/release-preflight-fba37dfe.md#同版整套检查)

- **借调 S**：`f8df2d48` 两种服务器设置各 202 项，回执明列 `test_secondments.py`；其应用代码与 `fba37dfe` 相同，该借调测试文件 SHA-256 同为 `c9dcdd3fb5328890d5029a96f7c5473528e653033e1c8091ef4a4fffd6e3be8f`。早期同功能专项 `d1a12de1` 各 69 项，`28148672` 合并专项各 43 项且列有两个测试文件。行号为候选代码，按对应旧版回执的文件级运行范围反查断言。[最近借调回执](../group-timezones/dated-attendance-annual-carry-f8df2d48.json) · [早期借调回执](../secondments/server/secondment-dec03-d1a12de1-r5/result.json) · [合并专项](../single-site-cleanup/api-check.json)
- **周期 P**：`00d387d7` 自身服务器专项两种设置各 55 项，`0568d8f6` 合并专项各 16 项且回执明列 `test_attendance_period_review.py`。后者与 `fba37dfe` 对应测试文件 SHA-256 同为 `2887a2ee227e8722750ef72bf4d03b8debbe16e41a09893bbcf6df58f68fb5d2`。相对 `00d387d7`，本模块接口文件变化为一行职责称呼，共用鉴权及环境仍按各自受测版本解释。[周期专项说明](../attendance-period-review/README.md) · [周期专项原回执](../attendance-period-review/api-00d387d7-r1.json) · [合并复验](../training-course-files/api.json)
- 普通角色经真实登录取得独立会话，且检查 `is_super=false`。测试在部分情形更换同一个合成账号的绑定或权限后重新登录，适合验证身份范围切换。表中进一步说明是角色会话重读、既有管理员会话重读，还是独立数据库连接检查。普通角色成功计 10 个入口，其中考勤管理决定只覆盖 `keep`。另有 4 个入口的成功调用出自超级管理员，2 个未找到直接接口调用。[普通角色登录辅助函数](../../../apps/api/tests/test_insurance_piecework_visibility.py#L13) · [超级管理员会话夹具](../../../apps/api/tests/test_contract_directory_read_real_role.py#L41)

## 借调及工资分段（9 项）

表中地址均以 `/api/v1` 开头。

| 入口 | 普通角色成功及范围 | 无权或受限对照 | 后续回读及缺口 |
| --- | --- | --- | --- |
| `POST /hr/secondments` | S 真实登录、有借调管理权的普通人事专员在全公司范围登记成功，返回 201 和两个部门。 | S 仅管原部门、有同一管理权的角色收到 404；重叠日期、填入原部门均 409。缺少无借调管理权对照。 | S 全流程结束独立数据库连接核对最终两条借调记录、员工部门保持；无每次拒绝后由独立业务登录即时回读。 [断言](../../../apps/api/tests/test_secondments.py#L58) |
| `POST /hr/secondments/{secondment_id}/cancel` | S 成功取消由超级管理员执行；同时管理两个部门的普通人事专员正向待补。 | S 仅管原部门、有借调管理权的普通角色收到 404；已锁工资和登记调整后的超级管理员操作各 409。 | S 拒绝后超级管理员从既有会话成功取消，末尾独立数据库连接核对借调记录总数及员工部门；欠缺单次拒绝后取消字段、当前名单及受保护工资记录的独立业务回读。 [断言](../../../apps/api/tests/test_secondments.py#L69) · [工资锁定对照](../../../apps/api/tests/test_secondments.py#L212) |
| `GET /hr/secondments` | **仅实现**。符合借调管理、考勤读取或工资读取其中任一权限的人员按其可管部门和月份查询有效借调。 | 对应测试未直接调用名单。普通角色、无权限、部门越界及取消后名单需要实际核对。 | 无可追溯的此入口回读。 [接口实现](../../../apps/api/app/api/secondments.py#L138) |
| `GET /hr/secondments/departments` | S 合成普通角色同时拥有考勤、薪资读取等权限，按部门范围只返回原部门 ID。 | S 列表内容证明另一部门未纳入；各单项读权限分别允许以及缺少三类权限时拒绝待核对。 | 已有普通角色自身读取结果。 [断言](../../../apps/api/tests/test_secondments.py#L157) |
| `GET /attendance/secondments/{secondment_id}/days` | S 两个部门的普通角色先后登录。原部门 11 月仅查到 28 日，借入部门仅回 11 月 29–30 日和 12 月 1–2 日。 | S 两边日期裁剪已有断言；同一入口缺无考勤读取权及部门参数越界对照。普通排班和重算的越界检查属于其他入口。 | 两次角色会话各自读取本部门。 [断言](../../../apps/api/tests/test_secondments.py#L160) |
| `GET /payroll/secondments/{secondment_id}/details` | S 有金额查看权的两部门普通角色读到各自工资草稿分段。借入部门返回字段排除整单核对 ID，且按两个月核对金额。 | S 原部门账号指定借入部门收到 404；同入口缺薪资只读但无金额查看权对照。 | S 借入部门会话在超管登记分段后读回基本工资和奖金；锁定后普通角色回看分段待补。 [范围与字段](../../../apps/api/tests/test_secondments.py#L164) · [分段读回](../../../apps/api/tests/test_secondments.py#L209) |
| `GET /payroll/secondments/{secondment_id}/tasks` | S 原部门有金额查看权的普通角色读到目标月份唯一工资任务 ID。 | 待补无金额查看权、其他部门、其他月份及多方案边界。 | 已有普通角色自身读取结果。 [断言](../../../apps/api/tests/test_secondments.py#L168) |
| `GET /payroll/secondment-review/{detail_id}` | S 超级管理员读取整单，见未分配奖金和整单个人缴费。有金额查看权、具全公司范围的普通薪资专员成功读取待补。 | S 有金额查看权的部门薪资角色收到 404；缺全公司范围但无金额查看权的对照。 | 已有超级管理员直接读取及部门隔离，待补全公司普通薪资专员的新会话整单回读。 [部门拒绝](../../../apps/api/tests/test_secondments.py#L170) · [原整单读取](../../../apps/api/tests/test_secondments.py#L194) |
| `PUT /payroll/secondment-review/{detail_id}` | S 超级管理员成功登记奖金 120，整单汇总在响应里保持；有工资写权、金额查看和全公司范围的普通薪资专员正向待补。 | S 错误合计、整单个人缴费项目、旧版本均 409；缺全公司薪资只读、缺金额查看权、具有写权的部门角色三类对照。 | S 旧版本请求被拒后，先前独立的借入部门普通会话仍读到奖金 120；工资条由员工重新登录回看，同一月份只一张。尚无每次权限拒绝后以独立薪资登录核对整单、税费、分配登记人和原因。 [断言](../../../apps/api/tests/test_secondments.py#L194) |

## 考勤周期确认（7 项）

表中地址均以 `/api/v1` 开头。管理侧的普通锁定办理还要求全公司考勤管理范围。

| 入口 | 普通角色成功及范围 | 无权或受限对照 | 后续回读及缺口 |
| --- | --- | --- | --- |
| `GET /attendance/settings/period-reviews` | P 普通部门考勤管理员查看本部门 3 条，逐人办理后同一会话查待办总数为 0。 | P 普通员工调用管理列表 403。测试仅为本部门员工种入记录，待补两部门各有记录时的过滤，以及只读考勤角色独立正向。 | 既有普通会话可核对待办变化。 [员工拒绝](../../../apps/api/tests/test_attendance_period_review.py#L88) · [部门管理员读取](../../../apps/api/tests/test_attendance_period_review.py#L123) · [待办回读](../../../apps/api/tests/test_attendance_period_review.py#L144) |
| `GET /attendance/settings/period-reviews/{review_id}/history` | **仅实现**。考勤读取权并属于当前查询范围可查员工版本历史。 | 未见直接调用。部门考勤管理员或只读角色成功、其他部门 404、普通员工 403 待补。员工本人历史属于另一入口。 | 无可追溯的此入口回读。 [接口实现](../../../apps/api/app/api/attendance_period_review.py#L78) |
| `POST /attendance/settings/period-reviews/publish` | P 首版发布、同请求重试和更正版发布均由超级管理员会话执行。普通部门考勤管理员在本范围发布及更正待补。 | P 普通部门考勤管理员尝试为外部门员工发布收到 404；只有考勤读取权限的对照待补。 | P 员工独立登录读到发布和更正确实出现，原反馈保留；外部门发布失败后没有用该员工或有其范围的人重新登录核对版本和待办。 [发布账号](../../../apps/api/tests/test_attendance_period_review.py#L39) · [员工版本及越界](../../../apps/api/tests/test_attendance_period_review.py#L112) |
| `POST /attendance/settings/period-reviews/{review_id}/decision` | P 普通部门考勤管理员在范围内将过期记录设为 `keep`；锁定及复用既有锁定由超级管理员完成。普通全公司考勤管理员锁定正向待补。 | P 部门考勤管理员对本部门记录尝试 `lock` 得 404，证明公司范围门槛。超级管理员尝试锁定已变更摘要为 409。缺考勤只读及部门范围外 `keep` 对照。 | P 已有独立数据库连接核对锁定清单和普通会话查待办，部门拒绝后紧接超级管理员成功办理，欠缺办理前重新登录即时核对决定、待办与锁定。 [锁定和权限](../../../apps/api/tests/test_attendance_period_review.py#L109) · [保留及回读](../../../apps/api/tests/test_attendance_period_review.py#L136) |
| `GET /my/attendance/period-reviews` | P 本人真实登录读到本人三条，结果未给出员工 ID；换绑另一员工重新登录后空列表。 | 本人隔离有实测。夹具只有目标员工有记录，待补两个员工都各有记录时分别回读自己的列表。 | 已有两个登录身份各自读回。 [断言](../../../apps/api/tests/test_attendance_period_review.py#L88) |
| `GET /my/attendance/period-reviews/{review_id}/history` | P 员工重新登录后读取本人新旧两个版本及原回复，旧版本不可回复。 | P 另一员工重新登录访问此历史收到 404。 | 本人会话已独立于超级管理员发布会话，历史断言已覆盖更正前后的分钟和评论。 [另一员工拒绝](../../../apps/api/tests/test_attendance_period_review.py#L102) · [本人读回](../../../apps/api/tests/test_attendance_period_review.py#L114) |
| `POST /my/attendance/period-reviews/{review_id}/respond` | P 普通员工提交异议、同请求重试、更正后确认成功。 | P 另一员工 404，已回复状态不允许再提交不同动作、旧版回复及超过截止日均 409。 | P 管理员既有会话核对待办，员工后续重新登录核对旧回复、新版状态链，独立数据库连接核对锁定数。另一员工请求被拒后缺当场独立业务回读回复行和待办的前后对照。 [提交与拒绝](../../../apps/api/tests/test_attendance_period_review.py#L88) · [更正后回读](../../../apps/api/tests/test_attendance_period_review.py#L109) |

## 下一组服务器专项

同一候选版本优先完成**两部门的考勤周期确认**。在一套合成资料内为两部门各建员工样本。由普通部门考勤管理员发布、修订，所属员工登录反馈并查历史，另一部门考勤管理员核对列表及历史，分别用只有读取权、范围外的角色对照发布和办理拒绝。先由有全公司范围的普通考勤管理员完成一条符合锁定条件的记录，另外保留一条只办理 `keep`。每次拒绝后，用独立登录回查对应版本号、员工回复、处理决定、待办以及锁定编号和日报；用服务器回执关联提交、镜像、两种运行设置、用例编号和必要读回。这个单元直接补管理历史、普通发布和普通锁定三个主要缺口。

借调与工资分段紧接着用一条未锁的两部门合成借调串联两个最小单元。先补普通人事专员取消与两个参与部门名单，拒绝后独立读回借调、员工档案及名单；再补全公司普通薪资专员查整单与登记奖金，通过部门只读和无金额查看权对照，独立核对分段及整单金额、税费、归属记录和锁定前后状态。
