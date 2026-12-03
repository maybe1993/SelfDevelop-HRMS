const TYPES: Record<string, string> = {
  leave: '请假', overtime: '加班', business_trip: '出差', outing: '外出',
  makeup: '补卡', punch_correction: '补卡', compensatory: '调休',
  regular: '转正', transfer: '调动', resign: '离职', contract: '合同',
  salary_adjust: '调薪', si_change: '参保变更', training: '培训', schedule_change: '排班变更',
}

export function requestTypeLabel(kind: string): string {
  const label = TYPES[kind]
  return typeof label === 'string' ? label : '其他申请'
}

export function requestTitle(kind: string, title: unknown): string {
  if (typeof title === 'string' && title.trim()) return title.trim()
  const label = TYPES[kind]
  return typeof label === 'string' ? `${label}申请` : '待核对的申请'
}
