# 领域模型与业务不变式

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`docs/design/payroll-engine.md`（薪资实体）、`docs/design/rbac-and-security-design.md`（权限）

---

## 1. 模块边界

```mermaid
graph TD
  SYS[系统基座<br/>组织/用户/角色/权限/审计/字典]
  WF[审批引擎]
  HR[人事管理]
  ATT[考勤管理]
  SI[社保福利]
  PAY[薪资管理]
  TRN[培训管理]

  SYS --> WF
  SYS --> HR
  SYS --> ATT
  SYS --> PAY
  SYS --> SI
  SYS --> TRN
  WF --> HR
  WF --> ATT
  WF --> TRN
  ATT --> PAY
  SI --> PAY
  HR --> PAY
  HR --> ATT
```

**依赖规则（强制）**：

| 规则 | 说明 |
|---|---|
| 上层可依赖下层 | 薪资可读考勤与社保数据 |
| 下层**不得**依赖上层 | 考勤不得反查薪资 |
| **禁止跨模块直接写对方表** | 只能走服务接口或领域事件 |
| 主数据唯一归属 | 员工/组织主数据归系统基座，其余模块只读引用 |

> **前序教训**：HAP 项目因"重复主数据"导致人事与薪资口径打架。本系统严禁可编辑的副本。

---

## 2. 实体清单

### 2.1 系统基座

| 实体 | 关键字段 |
|---|---|
| `department` | code, name, parent_id, path, level, sort_no, status |
| `position` | code, name, dept_id, level, status |
| `employee` | employee_no, name, dept_id, position_id, manager_id, hire_date, leave_date, status |
| `user` | username, password_hash, employee_id, status, must_change_password |
| `role` | code, name, description |
| `role_permission` | role_id, permission_code |
| `user_role` | user_id, role_id |
| `data_scope_rule` | role_id, scope_type, target_dept_id |
| `dictionary` / `dict_item` | type, code, label, sort_no, status |
| `system_param` | param_key, param_value, value_type, description |
| `audit_log` | operator_id, action, target_type, target_id, detail, ip, created_at |
| `attachment` | biz_type, biz_id, filename, path, size, uploader_id |
| `import_batch` | batch_no, source, total/success/failed, status |

### 2.2 人事管理

| 实体 | 关键字段 |
|---|---|
| `employee_profile` | employee_id, id_card, education, emergency_contact, bank_account |
| `lifecycle_record` | employee_id, type(onboard/regular/transfer/resign), effective_date, approval_id, detail |
| `contract` | employee_id, contract_no, type, start_date, end_date, status(draft/active/expired/terminated/renewed) |
| `contract_change` | contract_id, change_type, before, after, effective_date |
| `contract_alert` | contract_id, alert_date, handled(bool), handler_id |

### 2.3 考勤管理

详见 `docs/design/attendance-and-import-api.md` §1。核心：`attendance_rule_group`、`shift`、`schedule`、`punch_record`、`daily_summary`、`leave_request`、`overtime_request`、`makeup_request`、`attendance_exception`。

### 2.4 薪资管理

详见 `docs/design/payroll-engine.md` §3。核心：`salary_scheme`、`salary_item`、`employee_salary_archive`、`payroll_task`、`payroll_detail`、`payroll_detail_item`、`tax_ledger`、`piecework_*`、`payslip_issue`、`payroll_adjustment`。

> **新增（用户确认）**：`employee_salary_archive.annual_salary` 为**每人**年薪总额；`payroll_setting.standard_workdays` 默认 **21.75**（2026-10-06 统一单基数，原 21.71 作废）。

### 2.5 社保福利

| 实体 | 关键字段 |
|---|---|
| `si_region` | code, name, province, city |
| `si_policy` | region_id, insurance_type, base_min, base_max, employee_rate, company_rate, effective_from/to |
| `employee_si_plan` | employee_id, region_id, policy_id, si_base, hf_base, effective_from/to, status |
| `si_change_record` | employee_id, type(add/reduce/transfer), effective_date, reason |
| `hf_policy` | region_id, base_min/max, rate_low, rate_high, effective_from/to |
| `welfare_plan` | employee_id, type, plan_name, coverage, effective_from/to |

### 2.6 培训管理

| 实体 | 关键字段 |
|---|---|
| `course` | code, name, category, duration_hours, status |
| `course_resource` | course_id, name, type, path |
| `training_plan` | name, course_id, start/end, location, capacity, status(draft/published/closed) |
| `training_enrollment` | plan_id, employee_id, status, enrolled_at |
| `training_record` | plan_id, employee_id, attended, score, completed_at |
| `question_bank` / `question` | category, type, content, options, answer |
| `exam_paper` | name, rule(random/specified), question_count |
| `exam_result` | employee_id, paper_id, score, detail |

### 2.7 审批

详见 `docs/design/approval-engine.md` §2。核心：`flow_template`、`flow_template_version`、`flow_node_def`、`flow_instance`、`flow_node_instance`、`flow_action_log`、`flow_cc`。

---

## 3. 编码规则

| 对象 | 规则 | 示例 |
|---|---|---|
| 工号 | `E` + 4 位序号 | `E0001` |
| 合同编号 | `HT` + YYYYMM + 序号 | `HT2026100001` |
| 算薪批次 | `PR` + YYYYMM + 序号 | `PR202610001` |
| 导入批次 | 系统侧 `ATT-YYYYMMDD-NNNN`；上游侧用 `client_batch_no` | |
| **幂等键** | 见下 | |

### 幂等键构造规则

| 场景 | 构造 |
|---|---|
| 算薪 | `payroll:{period}:{employee_id}:{scheme_id}:{rule_version}:{input_hash}` |
| 考勤导入批次 | `client_batch_no` |
| 考勤导入行 | `{external_id}:{业务唯一键}` |
| 审批推进 | `{instance_id}:{node_id}:{action}` |
| 计件数据 | `{batch_id}:{external_id}` |
| 事件消费 | `{event_type}:{event_id}` |

> 必须包含**规则版本**，否则规则变更后重算会被误判为重复。

---

## 4. 历史留痕与并发

| 机制 | 说明 |
|---|---|
| 通用审计字段 | `created_by/created_at/updated_by/updated_at` |
| 乐观锁 | `version` 字段，`UPDATE ... WHERE id=? AND version=?` |
| 规则版本 | `rule_version` + `rule_snapshot(jsonb)` |
| 软删除 | `deleted_at`；**薪资与考勤明细不软删除**，用状态位 |
| 薪资历史 | **只追加，绝不覆盖**；锁定后仅能追加调整单 |

> **前序教训**：HAP 项目中字段精度被平台截断为整数。本系统所有金额 `NUMERIC(18,2)`、中间量 `NUMERIC(18,4)`，从第一次写入就定精度。

---

## 5. 业务不变式（INV）

### 组织与人事
| ID | 不变式 | 违反后果 |
|---|---|---|
| INV-001 | 部门树不得成环 | 层级计算死循环 |
| INV-002 | 员工同一时间仅一个有效主部门 | 权限范围歧义 |
| INV-003 | 员工唯一工号 | 主数据错乱 |
| INV-004 | 已离职员工不可提交申请 | 数据污染 |
| INV-005 | 合同生效期不得重叠 | 合同歧义 |
| INV-006 | 已解除合同不可再续签 | 业务逻辑错误 |

### 考勤
| ID | 不变式 | 违反后果 |
|---|---|---|
| INV-010 | 一人同一工作日最多一条有效排班 | 工时重复计算 |
| INV-011 | 一员工一日仅一条 `daily_summary` | 汇总冲突 |
| INV-012 | 加班三分必须独立存储 | 加班费计算错误 |
| INV-013 | 跨日班次归属其开始日 | 跨月断裂 |
| INV-014 | 已审批请假与加班不可重复计入工时 | 工时虚增 |
| INV-015 | 人工修正过的数据不被同源导入覆盖 | 修正丢失 |

### 薪资
| ID | 不变式 | 违反后果 |
|---|---|---|
| INV-020 | 一员工一期间仅一条有效薪资档案 | 计算口径歧义 |
| INV-021 | 薪资项依赖图无环 | 求值死循环 |
| INV-022 | 公式只能引用白名单字段与函数 | 远程代码执行 |
| INV-023 | **已锁定工资单不可覆盖** | 历史工资被篡改 |
| INV-024 | 个税台账只在锁定时累加，重复锁定幂等跳过 | 累计个税错 |
| INV-025 | 社保/个税规则未命中必须报错阻断 | 静默算错钱 |
| INV-026 | 计算必须快照输入与规则版本 | 历史工资不可解释 |
| INV-027 | 社保基数必须被上下限 clamp | 缴纳违规 |
| INV-028 | 年薪金额逐人存储，不使用统一方案金额 | 部分人薪资错误 |
| INV-029 | 折算月工作日来自配置（默认 21.75，单基数），不得硬编码 | 政策调整需改代码 |

### 审批
| ID | 不变式 | 违反后果 |
|---|---|---|
| INV-030 | 流程实例必须绑定模板版本 | 改模板影响运行中流程 |
| INV-031 | 同一实例同一时刻仅一个有效待办节点 | 重复审批 |
| INV-032 | 审批动作日志不可修改 | 审计失效 |
| INV-033 | 事件消费幂等 | 重复扣减 |

### 权限
| ID | 不变式 | 违反后果 |
|---|---|---|
| INV-040 | 权限判定一律服务端 | 越权 |
| INV-041 | 越权返回 404 不泄露存在性 | 信息泄露 |
| INV-042 | 导出权限独立于查看权限 | 批量泄露 |
| INV-043 | 日志不记录完整证件号/银行号/口令 | 二次泄露 |

> **不变式必须落为数据库约束或代码断言，并逐条有测试。** 这些是 W5/W9 验收的直接依据。

---

## 6. 数据量估算（5000 人）

| 数据 | 年增量 | 策略 |
|---|---|---|
| 打卡原始记录 | 5000 人 × 2 次/天 × 300 天 ≈ **300 万条/年** | 按月分区；热数据 1 年，冷数据归档 |
| 日考勤汇总 | 5000 × 300 = **150 万条/年** | 按月分区 |
| 工资单明细 | 5000 × 12 × ~15 项 = **90 万条/年** | 常规索引 |
| 审批动作 | ≈ 20 万/年 | 常规 |
| 审计日志 | ≈ 200 万/年 | 按月分区 + 保留期 |
| 考勤导入原始 | 与打卡量相当 | `raw_payload` 存 JSONB，**保留 1 年** |

**索引要点**：
- `punch_record(employee_id, work_date)`
- `daily_summary(employee_id, work_date)` 唯一索引
- `payroll_detail(task_id, employee_id)`
- `tax_ledger(employee_id, tax_year)` 唯一索引
- 导入批次 `(source_system, client_batch_no)` 唯一索引

---

## 7. 开放问题

| # | 问题 | 建议 |
|---|---|---|
| 1 | 数据保留年限（打卡、审计） | 打卡 ≥2 年、审计 3 年 |
| 2 | 是否需要软删除全部实体 | 建议业务单据用状态位而非软删除 |
| 3 | 跨部门借调如何建模 | `待确认` |