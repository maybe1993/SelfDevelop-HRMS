/**
 * 人事管理 API 客户端。
 *
 * 字段名与后端 hr.py 保持一致。薪资相关字段无权时后端会拒绝或脱敏，
 * 前端不做任何本地金额计算——金额只能由服务端算。
 */
import { api } from './client'

interface RosterFilters { keyword?: string; department_id?: number; status?: string }
function rosterQuery(params: RosterFilters & { page?: number; page_size?: number }) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value))
  }
  return query.toString()
}

export interface RosterItem {
  id: number
  employee_no: string
  name: string
  department_id: number | null
  department_name: string | null
  position_id: number | null
  position_name: string | null
  status: string
  status_label: string
  hire_date: string | null
  leave_date: string | null
  last_pay_date?: string | null
  tenure: { days: number | '***'; years: number | '***'; months: number | '***'; text: string } | null
  contract: {
    contract_no: string
    contract_type?: string
    start_date?: string
    end_date: string | null
    days_left: number | null
  } | null
  phone: string | null
  email: string | null
  gender: string | null
  id_card_masked: string | null
  emergency_contact: string | null
  emergency_phone: string | null
}

export interface EmployeeDetail extends RosterItem {
  profile: {
    gender: string | null
    birth_date: string | null
    phone: string | null
    email: string | null
    address: string | null
    emergency_contact: string | null
    emergency_phone: string | null
    id_card_masked: string | null
    previous_employer: string | null
    remark: string | null
  }
  contracts: {
    id: number; contract_no: string; contract_type: string
    start_date: string; end_date: string | null
    terminated: boolean; days_left: number | null
  }[]
  lifecycle: {
    action: string; status_after: string
    effective_date: string; last_pay_date?: string | null; reason: string | null
  }[]
}

export interface Position {
  id: number
  code: string
  name: string
  level: number
  department_id: number | null
  status: string
}

/** W11：合同台账行 */
export interface ContractRowItem {
  id: number
  employee_id: number
  employee_name: string
  employee_no: string
  contract_no: string
  contract_type: string
  contract_category: string
  contract_category_label: string
  signed_date: string | null
  start_date: string
  end_date: string | null
  probation_months: number | null
  renewal_count: number
  terminated: boolean
  terminated_date: string | null
  days_left: number | null
  status: string
  remark: string | null
}

export interface ExpiringContract {
  employee_id: number
  employee_name: string
  contract_no: string
  status: string
  end_date: string | null
  days_left: number | null
}

/** 生命周期动作。与后端 hr_lifecycle 的事件名一致。 */
export type LifecycleAction = 'hire' | 'confirm' | 'transfer' | 'rehire' | 'resign'

export interface PersonnelEffect {
  id: number
  instance_id: number
  employee_id: number
  employee_name: string
  business_type: 'regular' | 'transfer' | 'resign'
  effective_date: string
  last_work_date?: string | null
  last_pay_date?: string | null
  status: string
  target_department_name: string | null
  target_position_name: string | null
  message: string
  cancellation_reason: string | null
  can_apply: boolean
  can_cancel: boolean
}

export const hrApi = {
  personnelEffects: (status: string, page: number) => {
    const query = new URLSearchParams({ page: String(page), page_size: '10' })
    if (status) query.set('status', status)
    return api.get<{ items: PersonnelEffect[]; total: number; as_of: string }>(
      `/v1/hr/personnel-effects?${query}`,
    )
  },
  applyPersonnelEffect: (id: number) => api.post(`/v1/hr/personnel-effects/${id}/apply`, {}),
  cancelPersonnelEffect: (id: number, reason: string) => api.post(`/v1/hr/personnel-effects/${id}/cancel`, { reason }),
  roster: (params: RosterFilters & { page?: number; page_size?: number }) =>
    api.get<{ total: number; items: RosterItem[] }>(`/v1/hr/roster?${rosterQuery(params)}`),
  exportRoster: (filters: RosterFilters) => api.download(`/v1/hr/roster/export?${rosterQuery(filters)}`),

  listPositions: () => api.get<Position[]>('/v1/hr/positions'),

  createPosition: (body: { code: string; name: string; level?: number; department_id?: number | null }) =>
    api.post<Position>('/v1/hr/positions', body),

  /** 入职 */
  createEmployee: (body: {
    employee_no?: string
    name: string
    hire_date: string
    department_id?: number | null
    position_id?: number | null
    phone?: string | null
    id_card?: string | null
  }) => api.post<{ id: number; employee_no: string; status: string }>('/v1/hr/employees', body),

  /** 员工详情（花名册详情抽屉） */
  employeeDetail: (employeeId: number) =>
    api.get<EmployeeDetail>(`/v1/hr/employees/${employeeId}`),

  /** 维护人事档案扩展字段 */
  upsertProfile: (
    employeeId: number,
    body: {
      gender?: string | null
      birth_date?: string | null
      phone?: string | null
      email?: string | null
      address?: string | null
      emergency_contact?: string | null
      emergency_phone?: string | null
      id_card?: string | null
      previous_employer?: string | null
      remark?: string | null
    },
  ) => api.put<{ message: string }>(`/v1/hr/employees/${employeeId}/profile`, body),

  /** 转正 / 调动 / 离职 / 返聘 */
  lifecycle: (
    employeeId: number,
    body: {
      action: LifecycleAction
      effective_date: string
      last_pay_date?: string
      department_id?: number | null
      position_id?: number | null
      reason?: string | null
    },
  ) =>
    api.post<{
      employee_id: number
      status_before: string
      status_after: string
      status_label: string
      message: string
    }>(`/v1/hr/employees/${employeeId}/lifecycle`, body),

  expiringContracts: (warnDays = 30) =>
    api.get<ExpiringContract[]>(`/v1/hr/contracts/expiring?warn_days=${warnDays}`),

  createContract: (
    employeeId: number,
    body: {
      contract_no: string
      start_date: string
      end_date?: string | null
      contract_type?: string
      contract_category?: string
      signed_date?: string
      probation_months?: number
    },
  ) =>
    api.post<{ id: number; message: string }>(`/v1/hr/contracts?employee_id=${employeeId}`, body),

  /** W11：合同台账（全部合同，含已解除/续签链） */
  listContracts: (qs: string) =>
    api.get<{ total: number; items: ContractRowItem[] }>(`/v1/hr/contracts?${qs}`),

  contractHistory: (id: number, page: number) => api.get<{
    total: number; page: number; page_size: number; items: {
      operation: string; source: 'approval' | 'manual'; created_at: string;
      before_terms: Record<string, unknown> | null; after_terms: Record<string, unknown> | null
    }[]
  }>(`/v1/hr/contracts/${id}/history?page=${page}&page_size=20`),

  /** W11：续签（生成 -R{n} 新合同） */
  renewContract: (
    contractId: number,
    body: {
      start_date: string
      end_date?: string | null
      signed_date?: string
      probation_months?: number
      remark?: string
    },
  ) => api.post<{ id: number; contract_no: string; message: string }>(
    `/v1/hr/contracts/${contractId}/renew`, body,
  ),

  /** W11：解除合同 */
  terminateContract: (contractId: number, body: { remark?: string }) =>
    api.post<{ id: number; message: string; idempotent?: boolean }>(
      `/v1/hr/contracts/${contractId}/terminate`, body,
    ),

  /** 薪资档案（年薪逐人配置）。金额由后端以 Decimal 处理。 */
  upsertSalaryProfile: (
    employeeId: number,
    body: {
      effective_from: string
      monthly_salary?: number | null
      annual_salary?: number | null
      annual_payout_mode?: string
      monthly_payout_ratio?: number
    },
  ) =>
    api.put<{ message: string }>(`/v1/hr/employees/${employeeId}/salary-profile`, body),
}

export const STATUS_META: Record<string, { text: string; color: string }> = {
  probation: { text: '试用期', color: 'orange' },
  active: { text: '在职', color: 'green' },
  left: { text: '已离职', color: 'default' },
}

export const ACTION_META: Record<LifecycleAction, { text: string; danger?: boolean }> = {
  hire: { text: '入职' },
  confirm: { text: '转正' },
  transfer: { text: '调动' },
  resign: { text: '离职', danger: true },
  rehire: { text: '返聘' },
}

/** 当前状态下**可执行**的动作。
 *  前端据此隐藏非法按钮，减少用户提交后才被拒的挫败感。
 *  注意：服务端仍会独立校验（前端隐藏不是安全边界）。
 */
export function availableActions(status: string): LifecycleAction[] {
  switch (status) {
    case 'probation':
      return ['confirm', 'transfer', 'resign']
    case 'active':
      return ['transfer', 'resign']
    case 'left':
      return ['rehire']
    default:
      return []
  }
}

/** 合同剩余天数的紧迫度分级。 */
export function contractUrgency(daysLeft: number | null): {
  text: string
  color: string
  level: 'none' | 'normal' | 'soon' | 'urgent' | 'expired'
} {
  if (daysLeft === null || daysLeft === undefined) {
    return { text: '无固定期限', color: 'default', level: 'none' }
  }
  if (daysLeft < 0) {
    return { text: `已过期 ${Math.abs(daysLeft)} 天`, color: 'red', level: 'expired' }
  }
  if (daysLeft <= 7) {
    return { text: `${daysLeft} 天后到期`, color: 'red', level: 'urgent' }
  }
  if (daysLeft <= 30) {
    return { text: `${daysLeft} 天后到期`, color: 'orange', level: 'soon' }
  }
  return { text: `${daysLeft} 天后到期`, color: 'default', level: 'normal' }
}
