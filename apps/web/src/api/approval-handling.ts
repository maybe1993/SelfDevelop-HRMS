import type { TodoItem } from './portal'
import { api } from './client'

export const handlingPermission = 'flow:manage_actions'
export const handlingActions = {
  approve: '批准', reject: '驳回申请', return: '退回重办',
  transfer: '转交', add_before: '前加签', add_after: '后加签',
} as const
export type HandlingAction = keyof typeof handlingActions
export const needsAssignee = (action: HandlingAction) => ['transfer', 'add_before', 'add_after'].includes(action)
export interface HandlingTask extends Partial<Pick<TodoItem, 'form' | 'leave_type_label' | 'field_access' | 'step_notes' | 'proof' | 'proof_submitted'>> {
  id: number; node_key: string; name: string; assignee_id: number | null; assignee_name?: string | null
  allowed_actions?: HandlingAction[]
}
export interface HandlingCase {
  id: number; business_type: string; business_type_label?: string; title?: string; applicant_name?: string
  submitted_at?: string | null; status: string; pending_nodes: HandlingTask[]
}
export interface HandlingDetail extends HandlingCase {
  leave_type_label?: string
  form: Record<string, unknown>; can_act?: boolean; content_hidden?: boolean; review_message?: string
  timeline: { action: string; actor_name?: string; target_name?: string; node_name?: string; comment?: string; at?: string }[]
}
export interface HandlingAssignee { id: number; name: string }
const path = '/v1/flow/handling'
export const handlingApi = {
  list: (page: number, status: string, unassignedOnly = false) => {
    const query = new URLSearchParams({ page: String(page), page_size: '20' })
    if (status) query.set('status', status)
    if (unassignedOnly) query.set('unassigned_only', 'true')
    return api.get<{ items: HandlingCase[]; total: number }>(path + '?' + query)
  },
  detail: (id: number) => api.get<HandlingDetail>(path + '/' + id),
  assignees: (id: number) => api.get<{ items: HandlingAssignee[] }>(path + '/' + id + '/assignees'),
  act: (id: number, node: number, body: { action: HandlingAction; reason: string; target_user_id?: number; field_updates?: {note: string} }) =>
    api.post<{ instance_id: number; status: string; message: string }>(path + '/' + id + '/tasks/' + node + '/act', body),
}
