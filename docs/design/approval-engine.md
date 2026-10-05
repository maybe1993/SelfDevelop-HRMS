# 可配置审批流引擎设计

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`IDEA.md`（审批流程目标）

---

## 1. 目标与非目标

### 目标
- 自定义审批模板：多级、条件分支、会签/或签、加签/转交、抄送、撤回、催办。
- 覆盖请假、加班、补卡、转正、调动、离职、合同、薪资调整、社保变更、培训报名。

### 非目标
- ❌ 不做 BPMN 全量特性
- ❌ 不做子流程跨系统调用
- ❌ 不做外部 OA 双向同步
- ❌ 不动态执行任意代码

---

## 2. 领域模型

| 实体 | 说明 |
|---|---|
| `flow_template` | 流程模板（业务类型 + 当前发布版本） |
| `flow_template_version` | 模板版本（发布后不可变） |
| `flow_node_def` | 节点定义 |
| `flow_instance` | 流程实例（绑定模板版本快照） |
| `flow_node_instance` | 节点实例 |
| `flow_action_log` | 审批动作日志（不可篡改） |
| `flow_cc` | 抄送记录 |

> **关键不变式**：流程实例**必须绑定模板版本**。模板修改不影响运行中的实例（US-WF-12）。

---

## 3. 模板 DSL

```json
{
  "template_code": "LEAVE",
  "version": 3,
  "variables": ["applicant", "department", "leave_days", "leave_type"],
  "nodes": [
    {
      "id": "n1",
      "type": "approval",
      "name": "直属主管审批",
      "approver_rule": { "type": "direct_manager" },
      "timeout": {"hours": 24, "on_timeout": "remind"},
      "allow_transfer": true,
      "allow_add_sign": false,
      "reject_strategy": "to_previous"
    },
    {
      "id": "n2",
      "type": "condition",
      "condition": { "expr": "leave_days > 3" },
      "branches": {
        "true": ["n3"],
        "false": ["n4"]
      }
    },
    {
      "id": "n3",
      "type": "approval",
      "name": "HR 经理审批",
      "approver_rule": { "type": "role", "role": "hr_manager" }
    },
    {
      "id": "n4",
      "type": "cc",
      "name": "抄送部门",
      "cc_rule": { "type": "department_manager" }
    },
    { "id": "n5", "type": "end" }
  ]
}
```

### 3.1 节点类型

| type | 说明 |
|---|---|
| `approval` | 审批节点 |
| `condition` | 条件分支 |
| `cc_or` | 会签/或签（`need_all_or`、`min_approvals`） |
| `notify` | 抄送/通知 |
| `transfer` | 转交 |
| `end` | 结束 |

### 3.2 审批人规则 `approver_rule`

| type | 说明 |
|---|---|
| `direct_manager` | 直属主管 |
| `department_manager` | 部门负责人 |
| `role` | 指定角色（可多个人） |
| `specified_user` | 指定人 |
| `position` | 按岗位 |
| `expression` | 按表达式动态解析（引用业务变量） |

> **审批人离职/不存在时**：fail-safe —— 升级至上级；仍无解则标记为异常并通知管理员，**不静默跳过**。

---

## 4. 条件表达式

- **受限 DSL**：与薪资公式同一套 AST 白名单机制（禁用 `eval`）。
- **可用变量**：申请人、所属部门、直属主管、假别、请假天数、加班时长、金额、职级、目标岗位。
- **求值时机**：进入节点前、条件分支判定时、审批时（按配置）。
- **求值失败策略**：**fail-closed**（视为条件不成立，走 false 分支）。
  > 理由：条件失败若走 true 分支可能触发越权审批或错误扣薪。安全优先于可用性。

---

## 5. 运行时状态机

```mermaid
stateDiagram-v2
    [*] --> 草稿
    草稿 --> 审批中: 提交
    审批中 --> 审批中: 通过/驳回(流转)
    审批中 --> 已通过: 到达结束节点
    审批中 --> 已驳回: 驳回至发起人
    已驳回 --> [*]
    审批中 --> 已撤回: 发起人撤回
    已撤回 --> [*]
    审批中 --> 已终止: 管理员终止
    已终止 --> [*]
    已通过 --> [*]
```

### 5.1 驳回策略 `reject_strategy`

| 值 | 行为 |
|---|---|
| `to_previous` | 退回上一节点（默认） |
| `to_applicant` | 退回发起人 |

### 5.2 撤回 vs 终止

| 操作 | 执行人 | 限制 |
|---|---|---|
| **撤回** | 发起人本人 | 仅当流程尚未产生任何审批动作 |
| **终止** | 管理员 | 任意阶段，需记录原因 |

---

## 6. 会签/或签判定算法

```python
def evaluate_node(node, approvals, approvers):
    need = node.get("min_approvals", 1)
    if node["need_all_or"] == "all":
        return len(approvals) == len(approvers)          # 全部通过
    if node["need_all_or"] == "any":
        return len(approvals) >= 1                      # 任一通过
    return len(approvals) >= need                       # 达到最少通过数
```

- **去重**：同一审批人多次动作只计一次（同意后撤回意见不重复计数）。
- **代理**：若配置 `delegate_rule`，审批人休假时自动转代理。
- **超时**：默认投「同意」票或按模板配置（建议默认"按拒绝处理并提醒"，更安全）。
- **任一否决**：默认整体否决（可配置 `reject_mode: any/every`）。

---

## 7. 加签/转交

| 操作 | 语义 |
|---|---|
| 前加签 | 在当前审批人**之前**插入审批人，当前人后移 |
| 后加签 | 在当前审批人**之后**插入 |
| 并行加签 | 当前人同时与被加签人审批 |
| 转交 | 当前审批人移交给他人；**原审批人不保留意见** |

---

## 8. 待办与通知

- `flow_node_instance` 即待办来源。
- **去重**：同一节点同一人只生成一条待办。
- **超时提醒**：Celery beat 扫描 `timeout` 到期节点 → 生成提醒（可配置次数上限）。
- **催办限频**：同一节点催办间隔 ≥ 2 小时，每日 ≤ 3 次，避免打扰。

---

## 9. 审批留痕

每次动作记录：**动作类型 / 操作人 / 时间 / 意见 / 当时表单数据快照 / 模板版本号**。

> 保证：任意历史审批可完整还原「当时看到的是什么」，即使模板已改版。

---

## 10. 与业务模块的集成契约

业务单据通过**领域事件**声明需要审批；审批通过后回调业务模块。

### 10.1 请假审批通过

```mermaid
sequenceDiagram
    participant E as 员工
    participant A as 审批引擎
    participant L as 考勤域
    E->>A: 提交请假申请(3天)
    A->>A: 主管审批 → 通过
    A->>L: 事件 LeaveApproved(员工, 日期区间, 时长)
    L->>L: 扣减年假余额 + 生成考勤扣减
    L-->>E: 通知: 请假已通过
```

### 10.2 加班审批通过
`OvertimeApproved` → 写入 `overtime_request` → 计入 `daily_summary` 对应倍率加班工时。

### 10.3 合同审批通过
`ContractApproved` → 合同状态 `已生效` → 启动到期倒计时定时任务。

> **幂等消费**：事件带 `idempotency_key`，重复消费不重复扣减。

---

## 11. 性能与一致性

- 单事务内完成「节点推进 + 下一节点创建 + 待办生成」。
- **并发锁**：同一实例加 `pg_advisory_lock`，防并发审批重复推进。
- **幂等键**：`instance_id + node_id + action`。
- **重复提交防护**：发起人重复点提交 → 同一表单单号只创建一个实例。

---

## 12. 可配置性对照（IDEA.md）

| IDEA.md 要求 | 实现 |
|---|---|
| 审批流模板自定义 | `flow_template` + JSON DSL |
| 多级审批 | `nodes[]` 串行 |
| 条件分支 | `condition` 节点 + 受限表达式 |
| 会签/或签 | `cc_or` 节点 |
| 加签/转交 | 节点动作 + `transfer` 节点 |
| 抄送 | `notify` 节点 + `flow_cc` |
| 撤回 | 发起人撤回（限未审批） |
| 催办 | Celery beat 超时扫描 |
| 10 类申请场景 | 业务类型 + 模板绑定 |
| 配置变更留痕 | 版本号 + 动作日志 + 实例绑定版本 |

---

## 13. 测试矩阵

| 层 | 用例 |
|---|---|
| 单元 | 表达式求值（fail-closed）、会签判定、去重、代理 |
| 单元 | 审批人解析（各类 rule + 离职兜底） |
| 单元 | 状态机合法/非法迁移 |
| 集成 | 完整流程推进、并发审批锁、幂等消费 |
| E2E | 10 类场景各一条 |
| E2E | 模板改版后运行中实例不受影响（US-WF-12） |
| 安全 | 越权审批被拒、催办限频 |

---

## 14. 开放问题

| # | 问题 | 建议 |
|---|---|---|
| 1 | 会签超时默认投同意票还是拒绝？ | 建议拒绝（更安全），但需 HR 确认业务可接受度 |
| 2 | 审批人离职后如何转移？ | 建议升级至上级 + 通知管理员 |
| 3 | 代理/委托规则是否需要？ | 建议 MVP 支持简单委托（时间段） |
| 4 | 是否允许审批人修改表单数据？ | 建议不允许，只能退回让申请人修改 |