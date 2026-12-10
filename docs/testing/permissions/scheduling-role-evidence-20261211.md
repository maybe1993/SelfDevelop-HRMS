# 考勤设置、排班与对账的 11 个入口权限证据

## 核对范围

按 `94ed92bc` 到 `fba37dfe` 的静态路由增量核对 11 项，取证候选为 `35aa615e`。这五个接口文件及四份主要后台用例文件在 `fba37dfe` 与 `35aa615e` 一致。历史服务器结果仍按各自原版本引用。此次只查本地历史回执及提交，服务器完整结果、Safari、发布和业务验收证据未由本轮取得。[路由增量](route-delta-fba37dfe.json) · [服务器候选记录](../server-candidate-check/release-preflight-fba37dfe.md)

8 项找到普通角色成功请求，其中补排两项由功能级回执和版本内断言对应。综合工时确认和设置页的员工备选班次均有普通角色拒绝及超级管理员成功，尚缺获授权普通角色成功。分组时区地区清单已有实现和网页模拟，尚缺真实账号直接查清单。普通角色测试经正常登录并核对 `is_super=false`。少数测试轮换同一合成人员账号的权限或绑定，再登录取得新会话。[角色登录](../../../apps/api/tests/test_insurance_piecework_visibility.py#L13) · [考勤读入登录](../../../apps/api/tests/test_attendance_core_read_roles.py#L22)

## 历史服务器证据

| 标记 | 原受测版本和实际范围 |
| --- | --- |
| C | `986897cb` 综合工时专项，两种设置各 73 项，明列 `test_comprehensive_hours_preview.py`。该文件与候选一致。相较原版，综合工时接口所在文件的变化在分组相关方法，结清服务有一条工资月份已锁定提示改写。较早 `1bd6d192` 各 35 项，适用于原预览。 [结算回执](../comprehensive-hours/api-986897cb-r2.json) · [预览回执](../comprehensive-hours/api-1bd6d192-r2.json) |
| G | `80209826` 补排功能后台两种设置各 87 项，网页 72 项。后台公开回执止于专项总数、清单和日志指纹，版本内 `test_schedule_group_defaults.py` 与候选一致，公开摘要没有后台逐文件或逐用例结果。补排路由函数相对原版无变更，服务的两个分组辅助函数改名并更新本文件调用。 [专项回执](../schedule-group-defaults/server.json) |
| S | `3c60c336` 两种设置各 15 项，明列 `test_secondments.py` 和 `test_schedule_change_approval.py`。`92507f73` 各 5 项，明列借调测试。较新的 `f8df2d48` 各 202 项亦明列相同借调文件，该文件及本表 S 的四项入口源码与候选一致。 [排班角色回执](../schedule-export/change-roles-3c60c336.json) · [排班导出回执](../schedule-export/secondment-api-92507f73.json) · [整合回执](../group-timezones/dated-attendance-annual-carry-f8df2d48.json) |
| R | `50ce0d5f` 两种设置各 26 项，明列对账及实际时刻测试，两者及 `attendance.py` 与候选一致。早期 `1355e770` 各 91 项，保留 `355661c8` 首轮预查用例期望状态过时导致的 1 项失败。 [整合回执](../group-timezones/device-files-reconcile-50ce0d5f.json) · [早期回执说明](../attendance-import-reconciliation/README.md) |
| W | `2c7c0272` 时区选择网页 2 项，`1d186c50` 网页合并 32 项且列同文件 2 项。组件通过替换 `api.get` 注入成功和失败响应。分组生效时区后台专项 `0bc06b48` 各 10 项实际调用的是 `group-timezone-effective`。 [网页回执](../group-timezones/region-select-2c7c0272.json) · [网页整合](../group-timezones/import-and-settings-web-1d186c50.json) · [分组生效时间回执](../group-timezones/settings-capabilities-0bc06b48.json) |

## 逐入口核对

地址均以 `/api/v1` 开头。回读列区分新登录、既有另一个账号会话及数据库连接。

| 方法与入口 | 普通角色正向及对照 | 拒绝后回读与未覆盖项 |
| --- | --- | --- |
| `POST /attendance/settings/comprehensive-hours/{rule_id}/period-preview` | C 考勤只读与部门考勤只读均能预览本范围，实际工时和两个周期月份结果一致。部门角色无法查跨部门整条规则或范围外员工，均 `404`。只有员工中心权限 `403`。 | 拒绝组之后独立连接比对原日报编号、更新时间、签名及实际分钟。没有每次拒绝后新登录的业务回读。 [权限和日报断言](../../../apps/api/tests/test_comprehensive_hours_preview.py#L100) |
| `GET /attendance/settings/comprehensive-hours/{rule_id}/period-confirmation` | C 普通考勤只读从先前独立会话读到超级管理员保存的确认，响应完整等于保存值。 | 管理员重试保持原记录，更改原理由 `409` 后由前述只读会话读回原记录。该 GET 本身还缺部门越界、无考勤读取权及未确认记录返回空值的真实对照。 [读回断言](../../../apps/api/tests/test_comprehensive_hours_preview.py#L144) |
| `POST /attendance/settings/comprehensive-hours/{rule_id}/period-confirm` | C 保存正向均为超级管理员。普通考勤只读 `403`，普通考勤管理员有读写权但无算薪权限时改选工资月 `409`。部门范围越界及普通考勤管理员按既定工资月确认成功待补。 | 只读拒绝后随即由管理员保存，未先核对有无新增。更改原决定的 `409` 后由原只读会话读回原决定。改工资月被拒后用独立数据库连接核对原调休额度及已用额，未同时核对尝试确认的第二周期记录、结转来源及工资采用记录。 [确认、改工资月及额度](../../../apps/api/tests/test_comprehensive_hours_preview.py#L144) |
| `GET /attendance/settings/group-timezones` | W 源码检查考勤查看权限，返回地区清单。网页模拟验证可选地区、加载失败重试、选择值保留。 | 缺普通考勤只读 `200` 且返回真实地区，以及只有员工中心权限和无会话拒绝。分组生效时区角色回执对应另一个入口。 [接口实现](../../../apps/api/app/api/attendance_settings.py#L343) · [网页模拟](../../../apps/web/src/test/group-timezone-select.test.tsx) |
| `GET /attendance/schedule/export` | S 两个部门的普通角色均只有考勤查看与导出许可，按借调生效日各下载 1 条本范围排班。后台解析实际 Excel，核对表头、工号与姓名为文字、日期及班次。只有任一权限均 `403`，非法月份 `422`。 | 两个部门的对应角色重新登录并解析返回文件。没有每次拒绝后另一个登录的排班回读，这是读取入口。网页的下载行为也有合成响应验证。 [后台导出断言](../../../apps/api/tests/test_secondments.py#L369) · [网页与实际 Excel 对照](../schedule-export/frontend-download-20261204.md) |
| `POST /attendance/schedule/group-defaults/preview` | G 有考勤读写的普通考勤管理员取得可补排日期。只读 `403`；部门角色选外部员工 `404`，选本人负责员工但其被不可见分组覆盖时不给出分组名或班次，并提示不可确认。 | 既有超级管理员会话读取两名员工的排班，核对正向预览和权限拒绝组之后无变化。没有拒绝后逐次新登录或审批待办回读。 [预览不写入](../../../apps/api/tests/test_schedule_group_defaults.py#L50) · [角色和范围](../../../apps/api/tests/test_schedule_group_defaults.py#L117) |
| `POST /attendance/schedule/group-defaults/confirm` | G 普通考勤管理员按同一摘要补排 3 条，已有班次不被覆盖。只读 `403`，同摘要重复提交及分组改变后旧摘要 `409`。锁定且有调班待办的日期跳过。普通部门管理员在本部门成功和直接提交外部门员工拒绝均待补。 | 既有超级管理员读回补排结果和冲突后原排班。已锁且有待办的样本在成功补排另一日后用独立数据库连接确认同一待办仍在，原班次保留。只读拒绝后与预览对照合并回读，缺立即独立登录和拒绝后的待办与锁定回读。 [补排及原待办](../../../apps/api/tests/test_schedule_group_defaults.py#L57) · [旧摘要冲突](../../../apps/api/tests/test_schedule_group_defaults.py#L95) · [只读拒绝](../../../apps/api/tests/test_schedule_group_defaults.py#L117) |
| `GET /my/attendance/secondment-schedule` | S 只有员工中心权限的员工正常登录。启用明确备选班次前结果为空，启用后只列本人借调日及该方案允许的班次，无关备选不在响应。 | 已有员工会话的前后回读。尚未找到其他员工各用自身账号读取的对照，或无员工中心权限、账号未绑档案的直接请求结果。 [员工读取和方案边界](../../../apps/api/tests/test_secondments.py#L290) |
| `POST /my/attendance/secondment-schedule/change-requests` | S 普通员工提交本人借调日允许的班次，`201`、进入待审批。额外指定他人员工 ID `422`，非借调日 `404`，已有待办冲突和不在备选范围均 `409`。 | 员工用已有会话查本人待审批，另一个已有超级管理员会话读回原班，数据库查当前待办。方案停用或变更后审批被拒，两个已有会话读回原班和待审批。员工**提交**被拒后缺逐次独立会话即时核对本人的申请数、原班和审批待办。 [提交拒绝](../../../apps/api/tests/test_secondments.py#L290) · [成功和审批拒绝回读](../../../apps/api/tests/test_secondments.py#L320) |
| `GET /attendance/settings/schedule-change-versions/employee-shift-options` | S 超级管理员读到演示夜班，只有员工中心权限的员工同入口 `403`。有管理方案和维护排班权限且负责全公司的普通考勤管理员待实测成功。 | 待补普通考勤管理员只读、缺方案权限或仅负责部门时直接拒绝。原有普通角色对方案列表、查看来源、保存和启停的不同入口证据可作为准备。 [直接调用断言](../../../apps/api/tests/test_secondments.py#L303) · [权限实现](../../../apps/api/app/api/schedule_change_versions.py#L20) · [历史方案角色证据](../schedule-change-approval/README.md#各角色实际办理的事项) |
| `POST /attendance/reconciliation/{work_date}` | R 只有导入许可的普通考勤管理员取得三类差异，并核对人工更正后 09:15 的记录。仅本人范围的会话读到本人的 2 条差异，范围外工号 `404` 且不回显工号，只有考勤查看 `403`。 | 成功后和越界、无权拒绝后均从另一数据库连接核对源打卡、回执、排班、日报、月报、锁定等，并由已有管理员会话查重算状态和月报提示。2026-12-02 权限清单的同路径记录是 GET。 [普通角色对账](../../../apps/api/tests/test_punch_reconciliation.py#L26) · [范围及拒绝](../../../apps/api/tests/test_punch_reconciliation.py#L65) · [回读细目](../../../apps/api/tests/test_attendance_waiting_access.py#L140) · [GET 的独立记录](role-replay-0586bfa8/role-route-results.json) |

## 建议优先补齐的同版证据

1. 综合工时先跑普通部门考勤管理员本范围按既定工资月确认，普通只读直接查原确认，同时对只读提交、部门越界、无考勤查看权、擅自改选工资月逐次观察。用另一个有权账号回读确认、额度扣减、结转来源、工资采用状态和原锁定工资。
2. 真实登录直接访问分组时区地区清单与管理侧员工备选班次，分别跑有权普通角色及权限不足角色。备选班次检查有管理方案权且可维护排班的全公司范围，和同权限只管部门的对照。
3. 用两部门各一名员工核对补排的部门内成功、部门外拒绝、锁定和待办。为借调员工加另一个有独立资料的普通员工，核对只能读并提交本人。补排或调班提交被拒后，立即由另一个获授权账号回读原班、申请与待办。
