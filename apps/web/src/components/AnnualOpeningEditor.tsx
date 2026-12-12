import { Alert, Button, DatePicker, Input, InputNumber, Select, Space, Switch } from 'antd'
import dayjs from 'dayjs'
import type { OpeningInput, OpeningLine } from '../api/annual-payment-plans'

export default function AnnualOpeningEditor({ value, onChange, year, legacyThrough, required, locked, busy }: {
  value: OpeningInput | null; onChange: (value: OpeningInput | null) => void; year: number
  legacyThrough?: string | null; required: boolean; locked: boolean; busy: boolean
}) {
  const disabled = locked || busy
  function patchLine(index: number, changes: Partial<OpeningLine>) {
    if (value) onChange({ ...value, pending_deductions: value.pending_deductions.map((r, i) => i === index ? { ...r, ...changes } : r) })
  }
  return <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
    <Space><Switch aria-label="接续旧工资" checked={!!value} disabled={disabled || required} onChange={checked => onChange(checked ? {
      through_period: legacyThrough ?? `${year - 1}-12`, paid_annual: '', pending_deductions: [],
    } : null)} /><span>接续旧工资：核对已发年度款和待扣款</span></Space>
    {required && <Alert type="warning" message="本年已有历史工资，请逐月核对系统工资和原表，不能直接按已发 0 元计算。" />}
    {locked && <Alert type="info" message="本年已有工资处理记录，已采用的接续设置保留。需要更正时请联系薪资专员核对调整。" />}
    {value && <>
      <Space wrap>
        <span>接续到哪个月</span><DatePicker picker="month" aria-label="接续月份" disabled={disabled} value={value.through_period ? dayjs(`${value.through_period}-01`) : null}
          onChange={d => onChange({ ...value, through_period: d?.format('YYYY-MM') ?? '' })} />
        <span>本年已发年度款（元）</span><InputNumber<string> aria-label="接续已发年度款" stringMode min="0" precision={2} disabled={disabled} value={value.paid_annual}
          onChange={amount => onChange({ ...value, paid_annual: amount ?? '' })} />
      </Space>
      <p>按原工资记录核对。没有已发年度款请填写0；没有待扣款可保留空清单。</p>
      {value.pending_deductions.map((r, i) => <Space direction="vertical" key={i} style={{ borderBottom: '1px solid #eee', paddingBottom: 10, width: '100%' }}>
        <Space wrap>
          <DatePicker picker="month" aria-label={`待扣款${i + 1}原月份`} placeholder="原月份" disabled={disabled} value={r.period ? dayjs(`${r.period}-01`) : null}
            onChange={d => patchLine(i, { period: d?.format('YYYY-MM') ?? '' })} />
          <Select aria-label={`待扣款${i + 1}项目`} placeholder="待扣项目" style={{ width: 150 }} disabled={disabled} value={r.category || undefined}
            options={[{ value: 'attendance', label: '考勤待扣款' }, { value: 'social_insurance', label: '个人社保垫付' }, { value: 'housing_fund', label: '个人公积金垫付' }]}
            onChange={category => patchLine(i, { category, tax_treatment: category === 'attendance' ? '' : 'contribution_month' })} />
          <InputNumber<string> aria-label={`待扣款${i + 1}金额`} placeholder="待扣金额（元）" stringMode min="0" precision={2} disabled={disabled} value={r.amount}
            onChange={amount => patchLine(i, { amount: amount ?? '' })} />
          <Button disabled={disabled} onClick={() => onChange({ ...value, pending_deductions: value.pending_deductions.filter((_, n) => n !== i) })}>移除此项</Button>
        </Space>
        {r.category === 'attendance' ? <Select aria-label={`待扣款${i + 1}原核定方式`} placeholder="选择原核定处理方式" disabled={disabled} value={r.tax_treatment || undefined}
          options={[{ value: 'attendance_pre_tax', label: '原核定税前扣款' }, { value: 'attendance_after_tax', label: '原核定税后扣款' }]}
          onChange={tax_treatment => patchLine(i, { tax_treatment })} /> : r.category && <span>保留原缴费月份的核对依据，扣回垫付款不重新生成缴费记录。</span>}
        <Input aria-label={`待扣款${i + 1}说明`} placeholder="原扣款说明，例如11月公司垫付个人社保" maxLength={200} disabled={disabled} value={r.label} onChange={e => patchLine(i, { label: e.target.value })} />
      </Space>)}
      <Button disabled={disabled || value.pending_deductions.length >= 2000} onClick={() => onChange({ ...value, pending_deductions: [...value.pending_deductions, {
        period: value.through_period, category: '', amount: '', label: '', tax_treatment: '',
      }] })}>增加一笔原待扣款</Button>
    </>}
  </Space>
}
