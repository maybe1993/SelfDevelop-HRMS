import { Alert, Button, Radio, Space, Typography } from 'antd'
import type { PayrollReopenAdjustmentDecision, PayrollReopenAdjustmentReview as Review } from '../api/payroll-reopen'

const typeLabels = { supplement: '补发', reversal: '扣回', correction: '更正' }
const decisionLabels = { carry: '沿用到新版', included: '已计入新版' }

type Props = {
  review: Review
  decisions?: Partial<Record<number, PayrollReopenAdjustmentDecision>>
  showRows: boolean
  saved: boolean
  disabled: boolean
  ready: boolean
  change: (id: number, decision: PayrollReopenAdjustmentDecision) => void
  recalculate: () => void
}

export function PayrollReopenAdjustmentReview({ review, decisions, showRows, saved, disabled, ready, change, recalculate }: Props) {
  const rows = showRows ? review.rows : []
  const editable = !!rows.length && !saved
  return <section aria-label="原工资调整核对">
    <Typography.Title level={5}>原工资调整核对</Typography.Title>
    <Space direction="vertical" style={{ width: '100%' }}>
      {!review.complete && (!editable
        ? <Alert type="warning" showIcon message={saved && rows.length
          ? '草稿尚未完成原调整核对，请重新试算后逐笔确认。'
          : '请由有工资调整权限的薪资专员逐笔确认原调整。'} />
        : <p>逐笔确认沿用到新版还是已计入新版。原调整记录保留。</p>)}
      {rows.map((row, index) => {
        const decision = decisions?.[row.id] ?? (review.complete ? row.decision : null)
        return <fieldset key={row.id}>
          <legend>原调整第 {index + 1} 笔</legend>
          <p>{typeLabels[row.adjust_type]} {row.amount} 元</p>
          <p>{row.reason}</p>
          {editable ? <Radio.Group value={decision} disabled={disabled}
            onChange={event => {
              const value = event.target.value
              if (value === 'carry' || value === 'included') change(row.id, value)
            }}>
            <Radio value="carry">{decisionLabels.carry}</Radio>
            <Radio value="included">{decisionLabels.included}</Radio>
          </Radio.Group> : <p>{decision ? decisionLabels[decision] : '待确认'}</p>}
        </fieldset>
      })}
      {editable && <Button disabled={disabled || !ready} onClick={recalculate}>按原调整确认结果重新试算</Button>}
    </Space>
  </section>
}
