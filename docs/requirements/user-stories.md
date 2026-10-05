# 用户故事与优先级 Backlog

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`IDEA.md`、`docs/project-master-plan.md`

---

## 1. 角色

| 角色 | 简述 |
|---|---|
| 系统管理员（IT） | 账号、角色、权限、系统参数、审计 |
| HR 管理员 | 全部人事/考勤/薪资/社保/培训配置与审批 |
| 人事专员 | 花名册、档案、入离职、合同 |
| 考勤专员 | 规则组、班次、排班、异常、导入 |
| 薪资专员 | 薪资结构、算薪、工资条、个税 |
| 社保专员 | 参保政策、增减员、公积金 |
| 培训专员 | 课程、计划、报名、题库 |
| 部门主管 | 审批、查看本部门数据 |
| 部门经理 | 审批、查看本部门及下级数据 |
| 员工本人 | 自助查看与申请 |
| 只读审计 | 只读查看，不可修改 |

---

## 2. 用户故事

> 结构：ID / 角色 / 优先级 / Given-When-Then / 依赖

### 2.1 系统基座（W1）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-SYS-01 | 系统管理员 | Must | Given 已登录，When 创建部门并设置上下级，Then 组织树正确展示且不可成环 | — |
| US-SYS-02 | 系统管理员 | Must | Given 员工有上下级，When 移动部门，Then 其数据权限范围同步变化 | US-SYS-01 |
| US-SYS-03 | 系统管理员 | Must | Given 新用户，When 分配角色，Then 其菜单与按钮按角色显示 | — |
| US-SYS-04 | 系统管理员 | Must | Given 角色仅有本部门数据权限，When 查看他部门员工，Then 列表不可见该员工 | — |
| US-SYS-05 | 系统管理员 | Must | Given 用户无金额权限，When 查看工资单，Then 金额显示为 `***` | — |
| US-SYS-06 | 员工本人 | Must | Given 首次登录，When 未改初始密码，Then 强制跳转改密页 | — |
| US-SYS-07 | 任意用户 | Must | Given 会话超时，When 访问页面，Then 跳转登录而非报错 | — |
| US-SYS-08 | 系统管理员 | Must | Given 执行锁定工资操作，When 完成，Then 审计日志记录操作者与时间 | — |
| US-SYS-09 | 系统管理员 | Should | When 启用密码复杂度策略，Then 弱密码被拒绝 | — |
| US-SYS-10 | 系统管理员 | Should | Given 会话被撤销，When 使用旧 Cookie，Then 被拒绝 | — |

### 2.2 审批流（W2）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-WF-01 | HR 管理员 | Must | Given 配置三级串行审批，When 提交，Then 按顺序流转 | — |
| US-WF-02 | HR 管理员 | Must | Given 配置条件分支，When 金额 > 阈值，Then 走高管节点 | — |
| US-WF-03 | HR 管理员 | Must | Given 会签节点 3 人需 2 人通过，When 2 人同意，Then 通过 | — |
| US-WF-04 | HR 管理员 | Must | Given 或签节点，When 任一人同意，Then 通过 | — |
| US-WF-05 | 部门主管 | Must | Given 收到待办，When 同意，Then 流转到下一节点 | US-WF-01 |
| US-WF-06 | 部门主管 | Must | Given 审批中，When 驳回，Then 按配置退回上一节点或发起人 | — |
| US-WF-07 | 申请人 | Must | Given 提交后未处理，When 撤回，Then 流程终止且可重新提交 | — |
| US-WF-08 | 部门主管 | Must | Given 审批中，When 转交他人，Then 原审批人不再持有待办 | — |
| US-WF-09 | 部门主管 | Should | Given 审批中，When 前加签，Then 增加前置审批人 | — |
| US-WF-10 | 任意用户 | Must | Given 流程提交，When 查询审批历史，Then 完整显示每步动作与意见 | — |
| US-WF-11 | 部门主管 | Should | Given 待办超时，When 超过时限，Then 自动催办 | — |
| US-WF-12 | HR 管理员 | Must | Given 模板已发布，When 修改模板，Then 运行中实例仍用旧版本 | — |

### 2.3 人事管理（W3）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-HR-01 | 人事专员 | Must | Given 新员工入职，When 填写档案，Then 生成工号与员工记录 | US-SYS-01 |
| US-HR-02 | 人事专员 | Must | Given 员工在职，When 办理转正，Then 状态更新并记录审批 | US-WF-01 |
| US-HR-03 | 人事专员 | Must | Given 员工在职，When 办理调动，Then 部门/岗位变更并记录审批 | — |
| US-HR-04 | 人事专员 | Must | Given 员工在职，When 办理离职，Then 状态为离职且失去访问权 | — |
| US-HR-05 | 人事专员 | Must | Given 签订合同，When 录入起止日，Then 合同生效 | — |
| US-HR-06 | 人事专员 | Must | Given 合同临近到期，When 到达预警提前量，Then 生成预警 | — |
| US-HR-07 | 人事专员 | Must | Given 合同到期，When 续签，Then 生成新合同并保留历史 | — |
| US-HR-08 | 人事专员 | Must | Given 合同生效，When 变更，Then 保留变更记录 | — |
| US-HR-09 | 人事专员 | Must | Given 合同解除，When 操作，Then 合同终止且不可再续签 | — |
| US-HR-10 | 人事专员 | Should | When 上传合同附件，Then 可下载且权限受控 | — |
| US-HR-11 | HR 管理员 | Must | Given 筛选条件，When 查询花名册，Then 结果符合筛选且分页正确 | — |
| US-HR-12 | 人事专员 | Should | When 导出花名册，Then 导出内容符合数据权限 | US-SYS-04 |

### 2.4 考勤管理（W4）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-ATT-01 | 考勤专员 | Must | Given 配置班次，When 含跨日时段，Then 正确归属工作日 | — |
| US-ATT-02 | 考勤专员 | Must | Given 人员组绑定规则组，When 计算异常，Then 按该组规则 | — |
| US-ATT-03 | 考勤专员 | Must | Given 月视图，When 批量排班，Then 冲突时段被拒绝并高亮 | — |
| US-ATT-04 | 考勤专员 | Must | Given 三班倒配置，When 生成排班，Then 按序列轮转 | — |
| US-ATT-05 | 员工本人 | Must | Given 打卡，When 在有效窗口内，Then 判定正常 | — |
| US-ATT-06 | 员工本人 | Must | Given 迟到阈值 0 分钟，When 迟到，Then 生成异常并记录分钟数 | — |
| US-ATT-07 | 员工本人 | Must | Given 提交加班申请，When 审批通过，Then 计入对应倍率加班工时 | US-WF-05 |
| US-ATT-08 | 员工本人 | Must | Given 提交请假，When 审批通过，Then 扣减余额并扣除工时 | — |
| US-ATT-09 | 员工本人 | Must | Given 缺卡，When 提交补卡审批，Then 补卡通过后异常消除 | — |
| US-ATT-10 | 考勤专员 | Must | Given 打卡原始数据，When 汇总，Then 生成日考勤汇总 | — |
| US-ATT-11 | 考勤专员 | Must | Given 导入批次，When 映射字段并导入，Then 数据显示正确 | — |
| US-ATT-12 | 考勤专员 | Must | Given 同一批次重复导入，Then 不产生重复数据 | US-ATT-11 |
| US-ATT-13 | 考勤专员 | Must | Given 导入有错误行，When 预校验，Then 显示分类报告 | — |
| US-ATT-14 | 考勤专员 | Must | Given 导入完成，When 查询对账，Then 差异可查看 | — |
| US-ATT-15 | 考勤专员 | Should | Given 10 万行数据，When 导入，Then < 5 分钟完成 | US-ATT-11 |
| US-ATT-16 | 考勤专员 | Must | Given 人工修正数据，When 重新导入同源数据，Then 不覆盖修正 | — |
| US-ATT-17 | 员工本人 | Must | Given 月历，When 查看，Then 显示排班/加班/请假 | — |
| US-ATT-18 | 考勤专员 | Should | Given 导出排班，Then 导出符合数据权限 | US-SYS-04 |

### 2.5 薪资管理（W5）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-PAY-01 | 薪资专员 | Must | Given 配置薪资项公式，When 发布，Then 校验通过且可用 | — |
| US-PAY-02 | 薪资专员 | Must | Given 公式引用不存在的字段，When 发布，Then 被拒绝并定位字段 | — |
| US-PAY-03 | 薪资专员 | Must | Given 薪资项循环依赖，When 发布，Then 被拒绝 | — |
| US-PAY-04 | 薪资专员 | Must | Given 薪资档案，When 试算月薪，Then 结果符合 PAY-G01 | US-HR-01 |
| US-PAY-05 | 薪资专员 | Must | Given 年薪方案，When 试算，Then 50% 月摊 + 50% 年底 | — |
| US-PAY-06 | 薪资专员 | Must | Given 计时+加班，When 试算，Then 按 1.5/2/3 倍率计算 | US-ATT-07 |
| US-PAY-07 | 薪资专员 | Must | Given 计件数据，When 试算，Then 用该月生效单价 | — |
| US-PAY-08 | 薪资专员 | Must | Given 混合计件+计时，When 试算，Then 两部分独立求和 | — |
| US-PAY-09 | 薪资专员 | Must | Given 无社保规则，When 试算，Then 报错阻断而非静默按 0 | — |
| US-PAY-10 | 薪资专员 | Must | Given 锁定工资单，When 再次试算，Then 不覆盖已锁定数据 | — |
| US-PAY-11 | 薪资专员 | Must | Given 重复锁定，Then 台账不二次累加 | — |
| US-PAY-12 | 薪资专员 | Must | Given 锁定后需修正，When 提交调整单，Then 生成调整单而非覆盖 | — |
| US-PAY-13 | 薪资专员 | Must | Given 重开工资单，Then 台账反冲正确 | — |
| US-PAY-14 | 薪资专员 | Must | Given 个税专项附加扣除，When 计算，Then 累计预扣正确 | — |
| US-PAY-15 | 薪资专员 | Must | Given 锁定并发放，Then 员工端可见工资条 | US-PAY-10 |
| US-PAY-16 | 员工本人 | Must | Given 查看工资条，Then 分项金额清晰且可追溯 | US-PAY-15 |
| US-PAY-17 | 薪资专员 | Must | Given 试算 5000 人，Then < 5 分钟 | — |
| US-PAY-18 | 薪资专员 | Must | Given 规则变更，When 重算历史，Then 使用历史规则快照 | — |
| US-PAY-19 | 薪资专员 | Should | Given 导出银行代发文件，Then 格式符合模板 | — |

### 2.6 社保福利（W6）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-SI-01 | 社保专员 | Must | Given 配置参保地政策，When 设置上下限与比例，Then 生效 | — |
| US-SI-02 | 社保专员 | Must | Given 新政策生效期，When 重算历史，Then 仍用历史政策 | — |
| US-SI-03 | 社保专员 | Must | Given 员工参保方案，When 配置基数，Then 算薪联动 | US-PAY-04 |
| US-SI-04 | 社保专员 | Must | Given 基数超上限，When 计算，Then 被 clamp | — |
| US-SI-05 | 社保专员 | Must | Given 办理增减员，When 次月，Then 参保状态变化 | — |
| US-SI-06 | 社保专员 | Must | Given 公积金，When 配置比例，Then 计入扣款 | — |
| US-SI-07 | 社保专员 | Should | Given 补充福利，When 登记商业保险，Then 可查询 | — |

### 2.7 培训管理（W7）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-TRN-01 | 培训专员 | Must | Given 创建课程，When 保存，Then 可管理 | — |
| US-TRN-02 | 培训专员 | Must | Given 发布培训计划，When 员工报名，Then 记录报名 | — |
| US-TRN-03 | 培训专员 | Must | Given 容量已满，When 报名，Then 被拒绝 | — |
| US-TRN-04 | 培训专员 | Must | Given 培训结束，When 登记记录，Then 可查询完成情况 | — |
| US-TRN-05 | 员工本人 | Must | Given 我的培训，When 查看，Then 显示已报名课程 | US-TRN-02 |
| US-TRN-06 | 培训专员 | Should | Given 题库与随机组卷，When 生成，Then 题目分布均匀 | — |

### 2.8 员工端（W8）

| ID | 角色 | 优先级 | 验收标准 | 依赖 |
|---|---|---|---|---|
| US-EMP-01 | 员工本人 | Must | Given 移动端打开，When 首页，Then 显示待办与快捷申请 | — |
| US-EMP-02 | 员工本人 | Must | Given 查看我的考勤，Then 显示月历与工时 | US-ATT-17 |
| US-EMP-03 | 员工本人 | Must | Given 提交申请，Then 可查看审批进度 | US-WF-05 |
| US-EMP-04 | 员工本人 | Must | Given 查看我的合同，Then 显示起止与附件 | US-HR-05 |
| US-EMP-05 | 员工本人 | Must | Given 查看工资条，Then 金额正确且敏感字段脱敏 | US-PAY-16 |
| US-EMP-06 | 员工本人 | Must | Given 查看我的社保，Then 显示参保与缴费 | US-SI-03 |
| US-EMP-07 | 员工本人 | Must | Given 移动视口，When 操作，Then 无横向滚动且按钮拇指可达 | — |
| US-EMP-08 | 员工本人 | Must | Given 处理待办，When 同意/驳回，Then 状态正确更新 | US-WF-05 |

---

## 3. Backlog 汇总

| 优先级 | 数量 |
|---|---|
| Must | 74 |
| Should | 13 |
| Could | 0 |

### 3.1 按波次

| 波次 | 故事数 |
|---|---|
| W0 | —（工程基线） |
| W1 系统基座 | 10 |
| W2 审批流 | 12 |
| W3 人事 | 12 |
| W4 考勤 | 18 |
| W5 薪资 | 19 |
| W6 社保 | 7 |
| W7 培训 | 6 |
| W8 员工端 | 8 |

---

## 4. 端到端黄金路径（演示主线）

一条串起核心模块的 Must 故事：

1. `US-SYS-01/03` HR 配置组织与角色
2. `US-HR-01` 新员工入职建档
3. `US-ATT-03/04` 考勤专员排班
4. `US-ATT-11/12` 导入外部考勤数据（幂等）
5. `US-ATT-07` 员工提交加班 → `US-WF-05` 主管审批通过
6. `US-PAY-04/06` 薪资专员算薪（联动考勤加班）
7. `US-PAY-10/15` 锁定并发放工资条
8. `US-EMP-05` 员工端查看工资条

> 该路径是 W9 集成验收的最小演示脚本。