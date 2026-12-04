# 考勤管理模型与外部数据导入接口

> **状态**：草案（待评审）
> **日期**：2026-10-05
> **关联**：`IDEA.md`（考勤管理模块目标）、`docs/project-master-plan.md`

---

## 0. 本文档要解决的问题

用户已明确：**考勤数据暂定外部导入，预留接口给外部 App 使用。**

因此本设计**不实现**打卡机硬件协议，而是定义一份稳定、可对接、幂等、可追溯的导入契约。具体：

- 系统内部有完整的考勤模型（班次、排班、工时、异常）——因为**即使数据来自外部，算薪仍需内部口径**。
- 外部通过 API 导入原始打卡/排班/工时数据。
- 接口设计必须满足：重复上报不产生脏数据、字段映射可配置、上游字段变化不破契约、失败可定位、单批万级数据不超时。

---

## 1. 考勤域模型

### 1.1 核心实体

| 实体 | 说明 | 关键字段 |
|---|---|---|
| `attendance_rule_group` | **考勤规则组**（可绑定到人员组/部门/岗位） | code, name, shift_rule_id, punch_rule_id, overtime_rule_id, exception_rule_id, worktime_rule_id, effective_from/to, status |
| `rule_group_binding` | 规则组与人员范围的绑定 | rule_group_id, target_type(dept/post/staff_group), target_id, effective_from/to |
| `shift` | **班次模型**（支持跨日、分段、休息时段） | code, name, segments(jsonb: [{start,end,type:work/rest}]), cross_day(bool), work_minutes, rest_minutes |
| `schedule` | **排班记录** | employee_id, shift_id, work_date, source(manual/import/generated), external_id |
| `punch_record` | **打卡原始记录** | employee_id/external_id, punch_time, device_no, punch_type, raw_payload(jsonb) |
| `daily_summary` | **日考勤汇总**（算薪主输入） | employee_id, work_date, schedule_shift_id, standard_minutes, actual_minutes, workday_ot_minutes, restday_ot_minutes, holiday_ot_minutes, late_minutes, early_minutes, absent(bool), leave_minutes, exception_flags(jsonb) |
| `leave_request` | 请假申请 | employee_id, leave_type, start/end, duration_hours, reason, approval_id, status |
| `overtime_request` | 加班申请 | employee_id, start/end, duration_hours, ot_type(workday/restday/holiday), approval_id, status |
| `makeup_request` | 补卡申请 | employee_id, work_date, punch_time, type(punch_in/punch_out), reason, approval_id, status |
| `attendance_exception` | 考勤异常 | employee_id, work_date, type, detail, resolved(bool), source |
| `import_batch` | **导入批次** | batch_no, source_system, endpoint, total/success/duplicate/failed rows, status, started/finished_at |

### 1.2 关键不变式

- **INV-ATT-01**：一人同一工作日最多一条有效排班；跨时段重叠排班必须拒绝。
- **INV-ATT-02**：一员工一日只能一条 `daily_summary`（重算为覆盖，非追加）。
- **INV-ATT-03**：`daily_summary` 的加班三分（工作日/休息日/法定节假日）必须独立存储，**不得合并成单一加班字段**。
- **INV-ATT-04**：同一员工当日既有已审批请假又有加班时，工时不可重复计算。
- **INV-ATT-05**：跨日班次的归属工作日固定为其**开始日**，不允许在月末断裂。
- **INV-ATT-06**：已导入数据被人工修正后，再次导入同源数据**不得覆盖人工修正**（以人工优先，需 external_id 标记来源）。

---

## 2. 考勤规则组配置（应对复杂工厂场景）

规则组 = 一组可复用的考勤规则集合，不同人员组绑定不同规则组。

| 子规则 | 可配置参数（枚举优先，不用自由文本） |
|---|---|
| 班次规则 | 班次集合、默认班次、跨日班次是否允许 |
| 排班规则 | 排班周期（日/周/月）、轮转序列、连班上限、法定节假日覆盖、调休覆盖 |
| 打卡规则 | 打卡方式枚举（上班卡/下班卡/自由打卡/指纹/闸机/移动端/GPS）、上班有效窗口（提前 N 分钟）、下班有效窗口（延后 N 分钟）、**下班早于上班是否判定缺卡**、外勤打卡开关 |
| 加班规则 | 工作日/休息日/法定节假日倍率（默认 1.5/2/3）、加班申请是否必需、上限、调休抵扣开关 |
| 异常判定 | 迟到阈值（分钟）、早退阈值、旷工阈值（连续分钟）、缺卡判定、异地打卡阈值、未排班打卡处理 |
| 工时统计 | 跨日归属规则、跨月归属、请假扣减方式、是否扣全月 |

> 所有参数显式标注**单位**（分钟/小时/天），并带取值范围与默认值。

**穷举性检查**：同一功能的多种业务场景一律通过**选项/参数**区分，不为单个场景单独开发。

---

## 3. 工时统计（算薪输入口径）

| 指标 | 口径 |
|---|---|
| 标准工时 | 按排班班次的工作时段扣除休息时段计算 |
| 实际出勤工时 | 打卡有效区间（受打卡窗口裁剪） |
| 工作日加班 | 超出标准工时的部分（**1.5×**） |
| 休息日加班 | 休息日出勤（**2×**） |
| 法定节假日加班 | 法定节假日出勤（**3×**） |
| 请假扣减 | 按假别的扣减方式（病假/事假全扣、年假/婚假等不扣或部分） |

> 加班倍率来自生效日期化的倍率表，**不硬编码在计算路径**。

---

## 4. 外部考勤数据导入接口（重点）

### 4.1 设计原则

1. **幂等优先**：外部系统重推、网络重试**不得**产生重复数据。
2. **契约稳定**：字段映射可配置，上游加字段不破契约。
3. **批量异步**：万级数据不占用长事务，不超时。
4. **失败可定位**：精确到行、到字段的错误回传。
5. **先预检后入库**：正式写入前给上游一份校验报告。

### 4.2 接口清单

| # | 方法 | 路径 | 用途 | 幂等键 |
|---|---|---|---|---|
| 1 | `POST` | `/api/v1/attendance/import/batches` | 创建导入批次（可选，支持大文件分片） | client_batch_no |
| 2 | `POST` | `/api/v1/attendance/import/punches` | **打卡记录批量导入** | external_id + punch_time |
| 3 | `POST` | `/api/v1/attendance/import/schedules` | 排班结果导入 | external_id |
| 4 | `POST` | `/api/v1/attendance/import/summaries` | 日考勤汇总直接导入（外部已算好工时） | employee_no + work_date |
| 5 | `POST` | `/api/v1/attendance/import/piecework` | 计件数据导入 | external_id |
| 6 | `GET` | `/api/v1/attendance/import/batches/{batch_no}` | 批次状态/进度查询 | — |
| 7 | `GET` | `/api/v1/attendance/import/batches/{batch_no}/errors` | 下载错误明细 | — |
| 8 | `GET` | `/api/v1/attendance/reconciliation/{work_date}` | 查询本地统计和可见导入来源 | `attendance:import` |
| 9 | `POST` | `/api/v1/attendance/reconciliation/{work_date}` | 比较同日、同来源的完整外部清单 | `attendance:import` |
| 9 | `POST` | `/api/v1/attendance/webhook` | 预留：外部系统回调查询导入结果 | — |

> 接口 4 存在的原因：有的外部系统自己算工时，系统直接接收汇总以避免重复实现；此时需在映射配置中标记"数据来源=外部汇总"，算薪取该口径。

### 4.3 认证与鉴权

**生产环境**：
- `HMAC-SHA256` 签名。签名串 = `HTTP_METHOD + "\n" + PATH + "\n" + TIMESTAMP + "\n" + SHA256(body)`。
- Headers：`X-Signature`、`X-Timestamp`、`X-Client-Id`。
- 时间戳窗口 ±5 分钟（防重放）。
- 每个外部系统独立 `client_id` + 独立密钥，**密钥可轮换**（支持双密钥并存过渡期）。

**测试环境**：可放宽为 `X-Client-Id + X-Api-Key`，但**必须标注仅测试用**，不可带到生产。

**所有接口**：限流（按 client_id）、全量审计日志记录（谁、何时、导入多少行）。

### 4.4 幂等设计

**三级幂等**：

1. **批次级**：`client_batch_no` 唯一。重复提交同一批次号直接返回既有批次结果（`status=duplicate`）。
2. **行级**：`external_id` + 业务唯一键。已存在则判定为"重复行"，跳过并计入 `duplicate_rows`。
3. **请求级**：`Idempotency-Key` header（可选，防止同请求重发）。

**重复上报的返回语义**：

| 情形 | 处理 | 响应 |
|---|---|---|
| 全部首次成功 | 入库 | `status=success` |
| 完全重复（无新行） | 跳过，不报错 | `status=duplicate` |
| 部分重复 | 新行入库，重复行跳过 | `status=partial`，返回重复明细 |
| 冲突（同键不同内容） | 该行拒绝，进错误清单 | `status=partial` + conflict 错误码 |

> 关键：**重复上报不返回错误**，否则上游会无休止重试。冲突才报错。

### 4.5 数据映射（可配置，不硬编码）

映射关系存于 `field_mapping_config`，按 `source_system` + `mapping_version` 存取。

- 左侧系统字段，右侧来源列名，支持**按列名相似度自动匹配**。
- 映射配置可**保存复用**：同一来源第二次导入只需选择配置。
- **版本化**：上游字段变化时新增映射版本，旧版本保留以追溯历史数据。

**未映射/异常字段处理策略**：

| 情况 | 策略 |
|---|---|
| 必填字段未映射 | 拒绝整批（配置阶段即拦截） |
| 人员匹配不到 | 该行拒绝 → 错误清单（`PERSON_NOT_FOUND`） |
| 枚举值不认识 | 该行拒绝 → 错误清单（`ENUM_UNKNOWN`），但**错误消息列出合法值** |
| 日期格式错误 | 该行拒绝（`DATE_INVALID`） |
| 多余未识别字段 | **忽略但保留在 raw_payload**，不报错 |
| 未知新增字段 | 忽略，不破契约（版本化后可选映射） |

### 4.6 校验顺序与错误模型

```
① JSON Schema 结构校验 → ② 格式校验（日期/数值/枚举）→ ③ 业务校验（人员存在、期间有效、是否已排班）→ ④ 冲突/重复检测
```

统一错误响应：

```json
{
  "batch_no": "ATT-20241005-0001",
  "status": "partial",
  "total_rows": 5000,
  "success_rows": 4812,
  "duplicate_rows": 120,
  "failed_rows": 68,
  "errors": [
    {
      "row_number": 5,
      "external_id": "P-20241005-0005",
      "field": "punch_time",
      "code": "DATE_INVALID",
      "message": "打卡时间「25:00」不是有效时间格式",
      "retryable": false
    }
  ],
  "error_report_url": "/api/v1/attendance/import/batches/ATT-20241005-0001/errors"
}
```

**错误码表（节选）**：

| code | 含义 | 可重试 |
|---|---|---|
| `PERSON_NOT_FOUND` | 工号/员工号不存在 | 否 |
| `PERSON_INACTIVE` | 员工在该日期已离职 | 否 |
| `ENUM_UNKNOWN` | 枚举值不认识 | 否 |
| `DATE_INVALID` | 日期/时间格式错误 | 否 |
| `NUMBER_INVALID` | 数值格式错误 | 否 |
| `REQUIRED_FIELD_MISSING` | 必填字段为空 | 否 |
| `FIELD_NOT_MAPPED` | 字段未映射 | 否 |
| `DUPLICATE_ROW` | 重复行（已跳过，非错误） | — |
| `CONFLICT_CONTENT` | 相同幂等键但内容不同 | 否 |
| `SHIFT_CONFLICT` | 排班时段冲突 | 否 |
| `IMPORT_BATCH_NOT_READY` | 批次未初始化 | 是 |
| `RATE_LIMITED` | 触发限流 | 是 |
| `SIGNATURE_INVALID` | 签名校验失败 | 否 |
| `TIMESTAMP_EXPIRED` | 时间戳超出窗口 | 否 |

### 4.7 异步处理

- 上传/提交后立即返回 `batch_no`，不阻塞。
- Celery worker 解析：读取 → 校验 → 分批入库 → 更新进度。
- 前端向导轮询 `/batches/{batch_no}` 展示进度（已接收/已校验/已入库/失败）。
- 分批提交（每 N 行一事务），避免超大事务与长锁。

### 4.8 对账与回执

- 先查系统本地记录。未提供外部清单时，外部行数、匹配数和是否有差异为 `null`。
- 用 `source_system` 和 `records` 提供同日、同来源及当前人员范围的完整外部清单。记录格式沿用导入字段。确认外部当天确实没有打卡时，可提交空清单。一次最多比较同一来源的 20,000 条记录，汇总统计全部差异，明细显示前 1,000 条。
- 输出三类差异：**缺失**（外部有系统无）、**多余**（系统有外部无）、**不一致**（都有但内容不同）。
- 由考勤管理员核对外部原件和系统当前打卡。系统展示人工更正后的有效记录，对账只读取数据。
- 每次导入后生成回执（批次号、成功/重复/失败计数、错误报告链接）。

### 4.9 预留扩展

- **Webhook**：导入完成后回调外部系统（回调 URL 与密钥可配置）。
- **字段透传**：`raw_payload` 存 JSONB，上游新增字段不丢。
- **传输加密**：生产强制 HTTPS。

### 4.10 容量与性能目标（按 5000 人）

| 指标 | 目标 |
|---|---|
| 单批行数 | 支持至 20 万行 |
| 单批 10 万行导入 | **< 5 分钟** |
| 接口 QPS | 导入接口 ≥ 20 QPS（提交阶段） |
| 重复导入幂等率 | **100%** |

### 4.11 接口示例（主导入接口）

```yaml
POST /api/v1/attendance/import/punches
Headers:
  X-Client-Id: src-app-a
  X-Signature: <HMAC-SHA256>
  X-Timestamp: 1728000000
  X-Idempotency-Key: <uuid>
Body:
{
  "client_batch_no": "SRC-20241005-001",
  "mapping_version": "v1",
  "records": [
    {
      "external_id": "P-0001",
      "employee_no": "E001",
      "work_date": "2024-10-05",
      "punch_in": "08:22",
      "punch_out": "17:35",
      "device_no": "D-01"
    }
  ]
}
Response: 200
{ "batch_no": "ATT-20241005-0001", "status": "success",
  "total_rows": 1, "success_rows": 1, "duplicate_rows": 0, "failed_rows": 0 }
```

---

## 5. 与薪资模块的联动契约

算薪消费以下字段（口径固定）：

| 字段 | 口径 |
|---|---|
| `actual_minutes` | 实际出勤工时（扣休息） |
| `standard_minutes` | 按排班标准工时 |
| `workday_ot_minutes` | 工作日加班（1.5×） |
| `restday_ot_minutes` | 休息日加班（2×） |
| `holiday_ot_minutes` | 法定节假日加班（3×） |
| `late_minutes` / `early_minutes` | 迟到/早退分钟（用于扣款） |
| `leave_type` + `duration_hours` | 假别与时长（按假别扣减） |
| `absent` | 旷工标记（扣全日） |

**阻断规则**：员工当期**无 `daily_summary`** → 该员工算薪**阻断**（除非 HR 显式配置"允许按 0 工时"）。

---

## 6. 测试矩阵

| 层 | 用例（节选） |
|---|---|
| 单元 | 班次时段计算、跨日归属、加班三分拆分、有效打卡窗口裁剪 |
| 单元 | 映射自动匹配、枚举不认识、日期解析 |
| 集成 | 批次导入 → 汇总重算 → 算薪联动 |
| **契约** | OpenAPI 快照冻结，防止接口漂移 |
| **幂等** | 同一批次重放 3 次 → 数据不变；部分重复 → 仅新增新行 |
| **冲突** | 同 external_id 不同内容 → 拒绝该行 |
| **性能** | 10 万行 < 5 分钟 |
| 权限 | 越权导入被拒；无权限客户密钥无效 |
| 安全 | 签名错误、时间戳过期、重放攻击被拒 |
| E2E | 上传 → 映射 → 预校验 → 导入 → 结果与错误下载 |

---

## 7. 开放问题

| # | 问题 | 建议 | 待确认 |
|---|---|---|---|
| 1 | 外部系统的实际厂商与字段格式 | 未提供，先做通用映射 | 用户 |
| 2 | 是否需要双向同步（谁排班、谁为准） | MVP 单向：外部导入，系统不外推排班 | 用户 |
| 3 | 打卡设备是否需要直连 | MVP 只做导入接口，不直连 | 用户 |
| 4 | 数据保留年限（打卡原始数据） | 建议 ≥ 2 年（劳动仲裁时效），可归档 | HR |
| 5 | 是否需要外部系统查询算薪结果 | MVP 不开放，工资条在员工端 | 用户 |
