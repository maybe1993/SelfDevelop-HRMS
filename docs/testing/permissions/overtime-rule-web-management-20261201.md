# 加班规则管理页面：独立授权接续

状态：`PREPARED_NOT_RUN`。基于 `2f3663ee39d1e484a12847e11bf73c298d3569f0`，只准备网页和页面检查，不代表已构建、通过、部署或验收。本次没有运行本地或服务器测试，没有打开 Safari，也没有修改 API 应用、其他考勤面板或共用进展文档。

## 页面变化

- 加班规则维护改用 `attendance:overtime_rule_manage`。排班维护 `attendance:write`、考勤查看或重算权限均不能单独代替它。
- 有专权时可看到加班菜单、读取管理所需的名单。只开这项专权不会增加排班、其他考勤设置或人事档案菜单。
- 每条基础规则只有服务器明确返回 `can_manage: true` 才显示编辑、启停。返回 `false` 或没有该字段时均只读，管理员也不越过这项行确认。
- 受限范围新建、编辑必须选员工、职位或直属部门；切换范围类别会清空旧选择。公司范围可保留旧的未选范围基础设置，但页面说明“未选择不代表全公司”；另存规则存档前仍须选范围。
- 加班规则存档、来源读取和核对预览仍要求专权及全公司范围；启停还要求 `attendance:calculate`。只改变 `RuleVersionPanel`，其他公司级面板沿用原权限。
- 存档原规则选项只包含服务器确认可管理的启用规则。权限变化会关闭旧表单与确认；刷新后行已不可管理，旧编辑/停用操作不能继续采用。
- 新权限的提示显示“加班规则的管理权限”，不向用户展示权限码。

## 后端衔接

由主负责人独立处理，本提交不修改这些接口。

| 页面用途 | 客户端接口 | 衔接条件 |
| --- | --- | --- |
| 基础规则列表 | `GET /v1/attendance/overtime-rules` | 查看考勤按人员范围；专权也能读取。只返回整条范围可见规则，逐行返回 `can_manage` |
| 维护范围选项 | `GET /v1/attendance/settings/selector-options` | 专权可读本范围部门、职位选项 |
| 员工候选 | `GET /v1/staff-options/attendance?page=…&page_size=200` | 专权可分页读取本范围工号、姓名；不回退人事档案 |
| 能力说明 | `GET /v1/attendance/settings/capabilities` | 可为专权开放；已静态核对仅返回固定通用说明，不含人员或设置值 |
| 存档、来源、预览及启停 | `/v1/attendance/rule-versions` 家族 | 加班面板改用专权及公司范围；启停保留重算条件。共用服务供其他面板调用的旧管理条件不应被整体替换 |

`App.tsx` 已向页面传入当前账号，路由不需要增加其他个人资料读取。角色设置页按服务端权限目录显示，无需在前端硬编码新角色。权限码创建、旧角色如何得到新权限以及最终保存核对均由后端提交负责。

## 检查准备与边界

新增 `overtime-rule-management.test.tsx`，参数展开共12项：旧权限不能代替、专权独立维护、行明确拒绝/未确认、管理员同样遵守行确认、受限范围与公司存档分开、范围必选/切换/正常保存、名单失败、旧确认失效、撤权关闭表单、菜单不连带扩大，以及通俗权限提示。另在 `rule-versions.test.tsx` 新增可管理原规则正常存档检查。

对应旧检查只调整加班正向账号和专权期望，并保留原业务断言。新建 `overtimeRuleTestManager`，没有把专权塞入通用 `attendanceTestWriter`。`attendance-access.test.tsx` 的存档矩阵包含旧排班维护拒绝、仅专权可存档、专权加重算才启停；公司范围与旧弹窗检查继续保留。

建议服务器同版构建后，至少执行以下文件；本文件未声称它们已执行或通过：

- `overtime-rule-management.test.tsx`
- `settings-write-permission.test.tsx`
- `attendance-access.test.tsx`
- `company-attendance-scope.test.tsx`
- `rule-versions.test.tsx`
- `schedule-employee-candidates.test.tsx`
- `role-system.test.tsx`、`user-text.test.ts`

本地仅做文本差异、文件范围和指纹核对，不是 TypeScript 编译或运行验证。真实角色配置、服务器接口、公司范围/人员范围、正式资料保持、统一 Safari 及完整检查仍待主负责人安排，不能用本次静态准备代替。
