/**
 * 考勤数据导入 API 客户端。
 *
 * 对应 docs/design/attendance-and-import-api.md §4 契约。
 * 注意：导入接口使用独立的外部系统鉴权（HMAC），与员工登录会话分离。
 */
import { api } from './client'

/** 导入批次状态 */
export type ImportStatus = 'success' | 'duplicate' | 'partial' | 'failed'

export interface ImportErrorItem {
  row_number: number
  external_id: string | null
  field: string | null
  code: string
  message: string
  retryable: boolean
}

export interface PrecheckResult {
  time_context_token?: string | null
  // 字段名与后端 ImportResult.to_dict() 完全一致（attendance_import.py）
  total_rows: number
  success_rows: number
  duplicate_rows: number
  failed_rows: number
  error_summary: Record<string, number>
  errors: ImportErrorItem[]
  status?: ImportStatus
}

export interface ReconciliationValues {
  occurred_at?: string
  source_time_raw?: string
  local_timezone?: string
  employee_no: string
  punch_minute: number
  punch_type: string
}

export interface ReconciliationDifference {
  external_id: string
  kind: 'missing_in_local' | 'missing_in_external' | 'changed'
  external: ReconciliationValues | null
  local: ReconciliationValues | null
  manually_corrected: boolean
}

export interface ReconciliationResult {
  local_rows: number
  external_rows: number
  duplicate_external_rows: number
  matched_rows: number
  missing_in_local: number
  missing_in_external: number
  changed_rows: number
  has_difference: boolean
  details: ReconciliationDifference[]
  details_truncated: boolean
  note: string
}

/** 错误码 → 可读中文 + 修正建议。
 *  外部系统看到的也是这套文案，前端直接展示即可。 */
export const ERROR_CODE_LABELS: Record<string, { label: string; hint: string }> = {
  PERSON_NOT_FOUND: {
    label: '工号不存在',
    hint: '请确认工号是否已在系统的人事档案中建立，或先导入员工数据',
  },
  PERSON_INACTIVE: { label: '员工已离职', hint: '该员工在考勤日期前已离职，数据将被拒绝' },
  ENUM_UNKNOWN: { label: '填写内容不在可选范围', hint: '请按提示修改表格内容或表格列对应关系' },
  DATE_INVALID: { label: '日期或时间格式错误', hint: '请根据明细核对这一行的日期或打卡时间' },
  NUMBER_INVALID: { label: '数字格式不正确', hint: '请确认是合法数字，不要带单位或千分位' },
  REQUIRED_FIELD_MISSING: { label: '必填内容未填写', hint: '补齐该行必填内容后重新导入' },
  FIELD_NOT_MAPPED: { label: '表格列尚未对应', hint: '请在“表格列对应关系”步骤选择对应内容' },
  CONFLICT_CONTENT: {
    label: '相同标识但内容不同',
    hint: '该记录已存在且内容不一致，请确认是修改还是重复数据',
  },
  SHIFT_CONFLICT: { label: '排班时段冲突', hint: '同一员工同一时段被排了多个班次' },
  DUPLICATE_ROW: { label: '重复行', hint: '已跳过，不影响本次导入' },
}

export function describeError(code: string, field?: string | null): { label: string; hint: string } {
  if (code === 'DATE_INVALID' && field === 'work_date') {
    return { label: '日期格式错误', hint: '请填写日期，例如 2026-10-05、2026/10/05 或 20261005' }
  }
  if (code === 'DATE_INVALID' && field === 'punch_minute') {
    return { label: '打卡时间格式错误', hint: '请按小时和分钟填写打卡时间，例如 08:30 或 08:30:00' }
  }
  return (
    ERROR_CODE_LABELS[code] ?? { label: '数据校验未通过', hint: '请检查该行数据' }
  )
}

export const attendanceImportApi = {
  /**
   * 预校验：上传后先看有多少行会失败，不写库。
   * 对应导入向导第 3 步。
   */
  precheck: (records: unknown[], source = 'browser_csv') =>
    api.post<PrecheckResult>('/v1/attendance/import/precheck', source === 'browser_csv' ? { records } : {records, source_system:source}),

  /** 确认导入。 */
  commit: (payload: {
    client_batch_no: string
    source_system?: string
    mapping_version: string
    time_context_token?: string
    records: unknown[]
  }) => api.post<{ batch_no: string; status: ImportStatus; success_rows: number; duplicate_rows: number; failed_rows: number; errors: ImportErrorItem[] }>(
    '/v1/attendance/import/punches',
    payload,
  ),

  /** 批次状态查询（异步导入时轮询）。 */
  batchStatus: (batchNo: string) =>
    api.get<{ batch_no: string; status: ImportStatus; progress: number }>(
      `/v1/attendance/import/batches/${encodeURIComponent(batchNo)}`,
    ),

  /** 对账查询。 */
  reconciliation: (workDate: string) =>
    api.get<{
      local_rows: number
      source_systems: string[]
    }>(`/v1/attendance/reconciliation/${workDate}`),

  compare: (workDate: string, sourceSystem: string, records: unknown[]) =>
    api.post<ReconciliationResult>(`/v1/attendance/reconciliation/${workDate}`, {
      source_system: sourceSystem,
      records,
    }),
}
