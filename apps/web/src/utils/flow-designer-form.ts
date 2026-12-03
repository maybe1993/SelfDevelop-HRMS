import type { StepFieldAccess } from './approval-step-fields'
import { newRequestId } from './request-id'

export interface BranchCase { expr: string; targets: string[] }
export interface DueReminder { after_minutes: number; interval_minutes: number; max_count: number }
export interface FlowNode {
  id: string; type: string; name: string
  field_access?: StepFieldAccess
  due_reminder?: DueReminder
  key?: string; assignee_id?: number
  approver_rule?: { type: string; user_ids?: number[]; role?: string; position_id?: number }
  need_all_or?: string; min_approvals?: number; reject_strategy?: string; empty_action?: string
  condition?: { expr?: string }
  branches?: { true?: string[]; false?: string[]; cases?: BranchCase[]; else?: string[]; parallel?: boolean }
}
export interface FlowDefinition { config?: Record<string, unknown>; nodes: FlowNode[]; [key: string]: unknown }
export interface NodeFields {
  field_access?: StepFieldAccess
  due_reminder_enabled?: boolean; due_reminder?: DueReminder
  name: string; type: string; approver_type?: string; approver_user?: number[]
  approver_role?: string; approver_position?: number; need_all_or?: string; min_approvals?: number
  reject_strategy?: string; empty_action?: string; branch_parallel?: boolean; branch_cases?: BranchCase[]; branch_else?: string[]
}

export function editorNodes(definition: FlowDefinition) {
  return definition.nodes.map((node, i) => ({
    ...node, id: node.id || node.key || 'node-' + (i + 1),
    type: node.type === 'approve' ? 'approval' : node.type,
    ...(node.assignee_id && !node.approver_rule ? { approver_rule: { type: 'specified_user', user_ids: [node.assignee_id] } } : {}),
  }))
}

export function saveDefinition(original: FlowDefinition, nodes: FlowNode[]): FlowDefinition {
  const loaded = new Map(editorNodes(original).map((n, i) => [n.id, { display: n, raw: original.nodes[i] }]))
  return { ...original, nodes: nodes.map((node, index) => {
    const prior = loaded.get(node.id)
    if (prior && !prior.raw.id && !prior.raw.key && node.id !== 'node-' + (index + 1)) return node
    return prior && JSON.stringify(prior.display) === JSON.stringify(node) ? prior.raw : node
  }) }
}

export function nodeFields(node: FlowNode): NodeFields {
  const multi = !!node.branches?.cases?.length
  return {
    field_access: node.field_access, name: node.name, type: node.type, need_all_or: node.need_all_or ?? 'any',
    due_reminder_enabled: !!node.due_reminder, due_reminder: node.due_reminder,
    min_approvals: node.min_approvals ?? 1, approver_type: node.approver_rule?.type ?? 'direct_manager',
    approver_user: node.approver_rule?.user_ids, approver_role: node.approver_rule?.role,
    approver_position: node.approver_rule?.position_id, empty_action: node.empty_action ?? 'terminate',
    reject_strategy: node.reject_strategy ?? 'to_previous',
    branch_parallel: node.branches?.parallel ?? false,
    branch_cases: multi ? node.branches!.cases : [{ expr: node.condition?.expr ?? '', targets: node.branches?.true ?? [] }],
    branch_else: (multi ? node.branches?.else : node.branches?.false) ?? [],
  }
}

export function editedNode(values: NodeFields, prior: FlowNode | null): FlowNode {
  const { type } = values
  const node: FlowNode = { ...prior, id: prior?.id ?? newRequestId(), type, name: values.name.trim() }
  if (type === 'approval' && values.due_reminder_enabled && values.due_reminder) node.due_reminder = values.due_reminder
  else if (type !== 'approval' || values.due_reminder_enabled === false) delete node.due_reminder
  if (prior && type === prior.type) {
    const original = nodeFields(prior)
    const fields = Object.keys(values) as Array<keyof NodeFields>
    if (fields.every(key => key === 'name' || JSON.stringify(original[key]) === JSON.stringify(values[key]))) return node
  }
  if (prior && prior.type !== type) {
    delete node.approver_rule; delete node.assignee_id; delete node.need_all_or; delete node.min_approvals
    delete node.reject_strategy; delete node.empty_action; delete node.condition; delete node.branches
  }
  if (type === 'notify' && Array.isArray(values.approver_user)) {
    node.approver_rule = { type: 'specified_user', user_ids: values.approver_user }
  }
  if (['approval', 'cc_or', 'fill'].includes(type)) {
    const ruleType = values.approver_type ?? 'direct_manager'
    const rule = node.approver_rule?.type === ruleType ? { ...node.approver_rule } : { type: ruleType }
    if (ruleType === 'specified_user') rule.user_ids = values.approver_user
    if (ruleType === 'position') rule.position_id = values.approver_position
    if (ruleType === 'role') rule.role = values.approver_role
    node.approver_rule = rule
    if (node.assignee_id && (rule.type !== 'specified_user' || rule.user_ids?.length !== 1 || rule.user_ids[0] !== node.assignee_id)) delete node.assignee_id
    if (type !== 'cc_or') {
      node.empty_action = values.empty_action
      node.reject_strategy = values.reject_strategy
    }
    if (type === 'approval') {
      node.need_all_or = values.need_all_or
      if (node.need_all_or === 'count') node.min_approvals = values.min_approvals
      else delete node.min_approvals
    }
  }
  if (type === 'condition') {
    const cases = (values.branch_cases ?? []).map(c => ({ ...c, expr: c.expr.trim(), targets: c.targets ?? [] }))
    const branches = { ...node.branches }
    if (values.branch_parallel !== undefined && (values.branch_parallel || branches.parallel !== undefined)) {
      branches.parallel = values.branch_parallel
    }
    if (prior?.type === 'condition' && !prior.branches?.cases?.length && cases.length === 1 && (!branches.parallel || prior.branches?.parallel === true)) {
      node.condition = { ...node.condition, expr: cases[0].expr }
      branches.true = cases[0].targets; branches.false = values.branch_else ?? []
    } else {
      delete branches.true; delete branches.false
      branches.cases = cases; branches.else = values.branch_else ?? []
      if (node.condition?.expr) {
        const { expr: _old, ...rest } = node.condition
        if (Object.keys(rest).length) node.condition = rest
        else delete node.condition
      }
    }
    node.branches = branches
  }
  return node
}
