export interface OvertimeCompensation {
  state: 'verified' | 'review'
  pay_mode?: string
  effective_minutes?: number
  ratio?: string
  compensatory_ratio?: string
}

export function overtimeCompensationText(view: OvertimeCompensation | null | undefined, minutes: number, pending = false) {
  if (pending) return '考勤待重算'
  if (!view && !minutes) return '—'
  if (view?.state !== 'verified' || !Number.isSafeInteger(view.effective_minutes) || view.effective_minutes! < 0) return '补偿方式待核对'
  const rate = view.pay_mode === 'ot_pay' ? view.ratio : view.compensatory_ratio
  if (!rate || !Number.isFinite(Number(rate)) || Number(rate) <= 0) return '补偿方式待核对'
  if (view.pay_mode === 'ot_pay') return `${view.effective_minutes} 分钟按 ${Number(rate)} 倍计算加班费`
  if (view.pay_mode === 'compensatory') return `${view.effective_minutes} 分钟转调休，每加班 1 小时可换 ${Number(rate)} 小时调休`
  return '补偿方式待核对'
}
