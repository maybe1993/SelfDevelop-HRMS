// 历史单据可能只有假别代码。优先使用本次查询获准显示的名称。
const defaults = new Map(Object.entries({
  sick: '病假', personal: '事假', annual: '年假', marriage: '婚假', maternity: '产假',
  paternity: '陪产假', bereavement: '丧假', injury: '工伤假',
}))

export function leaveLabel(key: string, label?: string): string {
  if (key === '***') return key
  if (typeof label === 'string' && label.trim()) return label.trim()
  return defaults.get(key) ?? (/[一-龥]/.test(key) ? key : '假别待核对')
}
