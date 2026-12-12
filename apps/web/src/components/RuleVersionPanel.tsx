import { AttendanceWriteButton, useAttendanceConfirm, useAttendanceAccess } from './AttendanceAccess'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Form, Input, Select, Space, Table } from 'antd'
import dayjs from 'dayjs'
import { api } from '../api/client'
import { ErrorState } from './States'
import { useCurrentPage } from '../utils/use-current-page'

type Source = { pay_mode?: string; id: number; name: string; status: string; can_manage?: boolean }
type Version = { pay_mode?: string; id: number; name: string; version: number; effective_from: string; effective_to: string; scope_type: string; digest: string; consumer_state?: string; execution_event_id?: number }
type Result = { selected: Version | null; message: string; basis: string; reason: string }
const base = '/v1/attendance/rule-versions'
const scopeNames: Record<string, string> = { employee: '人员', position: '职位', department: '直属部门' }

function RuleVersionPanelContent({ sources, employees }: { sources: Source[]; employees: { id: number; name: string }[] }) {
  const isCurrentPage = useCurrentPage()
  const currentSources = useRef(sources); currentSources.current = sources
  const [rows, setRows] = useState<Version[]>([])
  const [error, setError] = useState<unknown>(null)
  const [result, setResult] = useState<Result | null>(null)
  const [busy, setBusy] = useState(false)
  const [source, setSource] = useState<{ id: number; digest: string } | null>(null)
  const [form] = Form.useForm()
  const [previewForm] = Form.useForm()
  const { message } = App.useApp()
  const modal = useAttendanceConfirm()
  const load = useCallback(async () => {
    try { setRows(await api.get<Version[]>(base)); setError(null) }
    catch (e) { setError(e) }
  }, [])
  useEffect(() => { void load() }, [load])
  const selectSource = async (id: number) => {
    setSource(null)
    try {
      const r = await api.get<{ digest: string }>(`${base}/sources/${id}`)
      // 快速切换选择时也不让旧请求覆盖当前选项。
      if (form.getFieldValue('source_id') === id) setSource({ id, digest: r.digest })
    } catch (e) { message.error(e instanceof Error ? e.message : '读取规则失败，请重选') }
  }
  const save = async () => {
    try {
      const v = await form.validateFields()
      if (!isCurrentPage()) return
      if (!source || source.id !== v.source_id || !currentSources.current.some(x => x.id === v.source_id && x.status === 'active' && x.pay_mode !== 'both' && x.can_manage === true)) throw new Error('请重新选择规则并等待读取完成')
      setBusy(true)
      await api.post(base, { ...v, expected_digest: source.digest })
      message.success('规则存档已保存。要用于计时，请选择“用于重算”。')
      setResult(null)
      await load()
    } catch (e) { if (e instanceof Error) message.error(e.message) }
    finally { setBusy(false) }
  }
  const preview = async () => {
    setResult(null)
    try {
      const v = await previewForm.validateFields()
      if (!isCurrentPage()) return
      setResult(await api.post<Result>(`${base}/preview`, v))
    } catch (e) { if (e instanceof Error) message.error(e.message) }
  }
  const changeExecution = (row: Version, action: 'enabled' | 'stopped') => modal.confirm({
    title: action === 'enabled' ? `将「${row.name}」用于之后的主动重算？` : `暂停「${row.name}」参与重算？`,
    content: action === 'enabled'
      ? `四种计时方式均可按页面所列条件使用。此版本适用于所选员工在 ${row.effective_from} 至 ${row.effective_to} 内符合规则的排班，含起止当天。启用后请重算相关日报，再按流程算薪。已锁定工资如需调整，请由薪资专员办理。`
      : '暂停后，符合此版本的员工、日期和排班类型会提示先核对规则。请确认设置后重新启用，再重算。',
    okText: action === 'enabled' ? '确认用于重算' : '确认暂停此版本',
    cancelText: '取消',
    onOk: async () => {
      try {
        await api.post(`${base}/${row.id}/execution/${action}`, { expected_digest: row.digest, expected_event_id: row.execution_event_id ?? 0 })
        message.success('状态已保存，请核对待更新考勤'); setResult(null); await load()
      } catch (e) { message.error(e instanceof Error ? e.message : '操作失败'); throw e }
    },
  }, 'companyOvertimeCalculate')
  const dateRules = [{ required: true, message: '请填写日期' }, { pattern: /^\d{4}-\d{2}-\d{2}$/, message: '请按年-月-日填写' }]
  return <Card title="规则版本核对" style={{ marginTop: 20 }}>
    <Alert type="info" showIcon message="先保存规则存档，再启用计时"
      description="存档保留保存时的设置。起止当天都算在内，开始日期不能早于原规则的计划生效日。需要计时时，在对应版本点击“用于重算”，再重算相关员工的日报。" />
    <Alert style={{ marginTop: 12 }} type="info" message="启用计时需要满足的设置" description={
      <ul style={{ margin: 0, paddingInlineStart: 20 }}>
        <li>仅按打卡须关闭审批，只用于当天班次和当天打卡。仅按审批、按重合时段和取较短均须开启审批。</li>
        <li>仅按审批和取较短都会扣除排班的工作和休息时段，重叠的时间只算一次。取较短时分别合计审批和打卡时长，两段可以不重合。按重合时段只计批准时段与有效打卡重合的部分。</li>
        <li>请选择指定员工，按加班开始日期归属，并按排班日历区分工作日、休息日和法定节假日。跨夜请使用需审批的计时方式，另在考勤设置启用开始日归属方案，并核对相邻日期的排班和打卡。</li>
        <li>开始和结束取卡范围均填 0，关闭重合时段单独打卡。最低申请时长、提前及补请天数填 0，额外休息扣除选择“不扣除”。</li>
        <li>有单日上限时先按上限截取，再检查是否达到起算时长，最后按计时单位向下取整。周、月上限用于须审批的规则，提交和最终批准时都检查，重叠时段只算一次。仅按打卡时，周、月上限均填 0。</li>
        <li>工作日、法定节假日付加班费，休息日可在加班费和调休中选一种。付加班费时，工作日、休息日和法定节假日分别至少为 1.5、2 和 3 倍。加班费在算薪时采用，调休在日报重算时按比例登记额度。转调休前请启用唯一且允许休息日加班转入的调休假别。</li>
      </ul>
    } />
    {error ? <ErrorState error={error} onRetry={load} /> : <>
      <Form form={form} layout="inline" initialValues={{ effective_from: dayjs().format('YYYY-MM-DD'), effective_to: dayjs().endOf('year').format('YYYY-MM-DD') }} style={{ marginTop: 16 }}>
        <Form.Item name="source_id" label="原规则" rules={[{ required: true, message: '请选择原规则' }]}>
          <Select aria-label="原规则" style={{ width: 220 }} options={sources.filter(x => x.status === 'active' && x.pay_mode !== 'both' && x.can_manage === true).map(x => ({ value: x.id, label: x.name }))} onChange={id => void selectSource(id)} />
        </Form.Item>
        <Form.Item name="effective_from" label="开始日期" rules={dateRules}><Input aria-label="版本开始日期" style={{ width: 140 }} /></Form.Item>
        <Form.Item name="effective_to" label="结束日期" rules={dateRules}><Input aria-label="版本结束日期" style={{ width: 140 }} /></Form.Item>
        <AttendanceWriteButton operation="companyOvertimeManage" disabled={!source} loading={busy} onClick={() => void save()}>保存规则存档</AttendanceWriteButton>
      </Form>
      <Table rowKey="id" size="small" style={{ marginTop: 16 }} dataSource={rows} pagination={{ pageSize: 10 }}
        columns={[{ title: '名称', dataIndex: 'name' }, { title: '版本', dataIndex: 'version' },
          { title: '范围层级', dataIndex: 'scope_type', render: (v: string) => scopeNames[v] ?? '待核对' },
          { title: '开始日期', dataIndex: 'effective_from' }, { title: '结束日期', dataIndex: 'effective_to' },
          { title: '计算状态', render: (_, r) => r.consumer_state === 'enabled' ? '已用于主动重算' : r.consumer_state === 'stopped' ? '已暂停，阻止重算' : '仅核对' },
          { title: '操作', render: (_, r) => r.pay_mode === 'both' && r.consumer_state !== 'enabled' ? '旧并用规则，仅供查阅' : <AttendanceWriteButton operation="companyOvertimeCalculate" onClick={() => changeExecution(r, r.consumer_state === 'enabled' ? 'stopped' : 'enabled')}>{r.consumer_state === 'enabled' ? '暂停此版本' : '用于重算'}</AttendanceWriteButton> }]} />
      <Form form={previewForm} layout="inline" initialValues={{ work_date: dayjs().format('YYYY-MM-DD'), rule_type: 'workday' }}>
        <Form.Item name="employee_id" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
          <Select aria-label="核对员工" showSearch optionFilterProp="label" style={{ width: 220 }} options={employees.map(x => ({ value: x.id, label: x.name }))} />
        </Form.Item>
        <Form.Item name="work_date" label="考勤日期" rules={dateRules}><Input aria-label="核对考勤日期" style={{ width: 140 }} /></Form.Item>
        <Form.Item name="rule_type" label="场景"><Select aria-label="核对场景" style={{ width: 140 }} options={[{ value: 'workday', label: '工作日' }, { value: 'restday', label: '休息日' }, { value: 'holiday', label: '法定节假日' }]} /></Form.Item>
        <Space><Button onClick={() => void preview()}>核对选用依据</Button><Button onClick={() => { setResult(null); void load() }}>刷新版本</Button></Space>
      </Form>
      {result && <Alert style={{ marginTop: 16 }} type={result.selected ? 'success' : 'warning'} showIcon
        message={result.selected ? `${result.selected.name}，版本${result.selected.version}，${result.selected.effective_from}至${result.selected.effective_to}` : result.reason}
        description={`${result.basis} ${result.message}`} />}
    </>}
  </Card>
}

export function RuleVersionPanel(props: Parameters<typeof RuleVersionPanelContent>[0]) {
  const access = useAttendanceAccess()
  return access.can('companyOvertimeManage') ? <RuleVersionPanelContent {...props} /> : null
}
