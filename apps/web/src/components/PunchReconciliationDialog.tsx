import { Alert, Checkbox, Descriptions, Input, Modal, Space, Table } from 'antd'
import { useEffect, useMemo, useRef, useState } from 'react'
import { attendanceImportApi, type ReconciliationDifference, type ReconciliationResult, type ReconciliationValues } from '../api/attendance'

const differenceLabels = { missing_in_local: '系统缺少', missing_in_external: '外部清单缺少', changed: '内容不同' }

function validDay(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const date = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

function showPunch(values: ReconciliationValues | null) {
  if (!values) return '—'
  const day = Math.floor(values.punch_minute / 1440)
  const hours = Math.floor(values.punch_minute / 60) % 24
  const minutes = values.punch_minute % 60
  const clock = `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`
  const kind = values.punch_type === 'punch_in' ? '上班打卡' : values.punch_type === 'punch_out' ? '下班打卡' : values.punch_type
  const timing = values.occurred_at ? ` · ${values.local_timezone ?? ''} · 原始打卡 ${values.source_time_raw ?? '未记录'} · 世界标准时间 ${values.occurred_at}` : ' · 仅有当地钟点'
  return `${values.employee_no} · ${day ? `+${day} 天 ` : ''}${clock} · ${kind}${timing}`
}

export default function PunchReconciliationDialog({ fileName, records, initialSource, onClose }: {
  fileName: string
  records: Record<string, unknown>[]
  initialSource: string
  onClose: () => void
}) {
  const dates = useMemo(() => new Set(records.map(row => String(row.work_date ?? ''))), [records])
  const invalidDate = [...dates].some(value => !validDay(value))
  const [date, setDate] = useState(() => dates.size === 1 && !invalidDate ? [...dates][0] : '')
  const [source, setSource] = useState(initialSource)
  const [sources, setSources] = useState<string[]>([])
  const [confirmed, setConfirmed] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<ReconciliationResult | null>(null)
  const active = useRef(true)
  useEffect(() => { active.current = true; return () => { active.current = false } }, [])
  useEffect(() => {
    setSources([])
    if (!validDay(date)) return
    let current = true
    void attendanceImportApi.reconciliation(date).then(info => {
      if (current) setSources(info.source_systems)
    }).catch(() => { /* 仍可按已知的导入来源查询。 */ })
    return () => { current = false }
  }, [date])

  const selected = useMemo(() => records.filter(row => row.work_date === date), [date, records])
  const ready = !invalidDate && validDay(date) && Boolean(source.trim()) && confirmed
    && (records.length === 0 || selected.length > 0) && selected.length <= 20000
  function reset() {
    setConfirmed(false)
    setError('')
    setResult(null)
  }

  async function compare() {
    if (!ready || loading) return
    setLoading(true)
    setError('')
    setResult(null)
    try {
      const report = await attendanceImportApi.compare(date, source.trim(), selected)
      if (active.current) setResult(report)
    } catch (reason) {
      if (active.current) setError(reason instanceof Error ? reason.message : '对账查询失败，请稍后重试。')
    } finally {
      if (active.current) setLoading(false)
    }
  }

  return <Modal open title="考勤导入对账" onCancel={onClose} onOk={() => void compare()}
    width={900} cancelText="关闭" okText="查询差异" okButtonProps={{ disabled: !ready }} confirmLoading={loading}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <span>{fileName}</span>
      <label>考勤日期 <Input type="date" value={date} disabled={loading}
        onChange={event => { setDate(event.target.value); reset() }} /></label>
      <label>导入来源 <Input value={source} list="punch-reconciliation-sources" maxLength={32} disabled={loading}
        onChange={event => { setSource(event.target.value); reset() }} /></label>
      <datalist id="punch-reconciliation-sources">
        {sources.map(name => <option key={name} value={name}>{name === 'browser_csv' ? '网页 CSV 导入' : name}</option>)}
      </datalist>
      {invalidDate && <Alert type="error" showIcon message="文件里有尚未按年、月、日填写的考勤日期，请核对文件和表格列后再查询。" />}
      {selected.length > 20000 && <Alert type="error" showIcon message="此日期超过 20000 条外部记录，暂不能按这份清单对账。" />}
      {date && !invalidDate && <span>这一天的外部记录共 {selected.length} 行。</span>}
      <Checkbox checked={confirmed} disabled={loading} onChange={event => setConfirmed(event.target.checked)}>
        我已核对文件，包含这一天、这个来源和我负责人员的完整外部打卡记录。
      </Checkbox>
      {error && <Alert type="error" showIcon message={error} />}
      {result && <>
        <Alert type={result.has_difference ? 'warning' : 'success'} showIcon
          message={result.has_difference ? '发现对账差异' : '核对结果一致'} description={result.note} />
        <Descriptions size="small" column={2}>
          <Descriptions.Item label="一致">{result.matched_rows}</Descriptions.Item>
          <Descriptions.Item label="系统缺少">{result.missing_in_local}</Descriptions.Item>
          <Descriptions.Item label="外部清单缺少">{result.missing_in_external}</Descriptions.Item>
          <Descriptions.Item label="内容不同">{result.changed_rows}</Descriptions.Item>
          {result.duplicate_external_rows > 0 && <Descriptions.Item label="外部重复行">{result.duplicate_external_rows}</Descriptions.Item>}
        </Descriptions>
        {result.details_truncated && <Alert type="info" showIcon message="明细显示前 1000 条，汇总数字包含所有差异。" />}
        {result.has_difference && <Table<ReconciliationDifference> size="small" rowKey="external_id" dataSource={result.details}
          pagination={{ pageSize: 20, showSizeChanger: false }} scroll={{ x: 650 }} columns={[
            { title: '记录标识', dataIndex: 'external_id' },
            { title: '差异', dataIndex: 'kind', render: (_, row) => differenceLabels[row.kind] },
            { title: '外部清单', render: (_, row) => showPunch(row.external) },
            { title: '系统记录', render: (_, row) => showPunch(row.local) },
            { title: '人工更正', render: (_, row) => row.manually_corrected ? '有' : '—' },
          ]} />}
      </>}
    </Space>
  </Modal>
}
