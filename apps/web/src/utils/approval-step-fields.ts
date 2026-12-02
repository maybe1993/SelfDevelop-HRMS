export type FieldMode = 'hidden' | 'readonly' | 'editable'
export type StepFieldAccess = Record<string, { mode: FieldMode; required: boolean }>
export interface StepField { value: string; label: string; editable: boolean }

export function stepAccessForSave(value: StepFieldAccess | undefined, nodeType: string, newStep: boolean) {
  if (!['approval', 'fill', 'cc_or'].includes(nodeType)) return undefined
  if (value === undefined) return newStep ? {} : undefined
  if (nodeType !== 'cc_or') return value
  return Object.fromEntries(Object.entries(value).map(([key, rule]) => [key, {
    mode: rule.mode === 'editable' ? 'readonly' as const : rule.mode,
    required: false,
  }]))
}
