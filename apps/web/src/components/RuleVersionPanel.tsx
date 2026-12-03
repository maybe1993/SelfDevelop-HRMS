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
      message.success('规则存档已保存；尚未参与实际计算')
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
    content: action === 'enabled' ? '只支持指定人员、当天班次的实际出勤（不需审批）或审批与打卡重合时段（需审批）；应用起算/取整/单日上限，补偿按这份规则中选定的方式办理。已有结果将提示待更新，需主动重算；不会自动改写工资。' : '暂停后该范围和日期的重算会被拦截，不自动改用旧规则。已有金额保留，需核对后重新启用。',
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
    <Alert type="info" showIcon message="先保存明确的版本，再核对某位员工会选用哪一条。"
      description="保存仅生成规则存档。另行确认“用于重算”后，指定人员的当天实际出勤或可信审批与完整上下班打卡的重合时段，可按起算、计时单位及单日上限调整加班分钟；跨日审批还须在考勤设置另行启用匹配的开始日归属方案；其他跨日归属、仅审批、取小值等组合仍须核对。空范围不当作全公司；同级范围和日期重叠时拒绝保存。版本保存后不随原设置的编辑或停用改变；日期包含起止当天。" />
    <Alert style={{ marginTop: 12 }} type="info" message="目前可使用的设置" description="按员工选择范围；选实际打卡且不需审批，或加班单与打卡重合时段且需审批；开始日归属、按排班日历判断类型、按归属日结转。取卡范围设 0。需要审批的规则可设周、月加班上限，0 表示该项不限。暂不启用提前申请天数等其他限制和额外休息。每段加班只能付加班费或转调休，分别使用已启用规则中的加班费倍率或调休比例。仅打卡模式沿用原出勤扣休口径。按正常出勤、请假或加班的应打卡时间分别选卡，只计已批准时段与相应打卡区间重合的部分；工作日剔除排班工作和休息段，重叠合并后按日取整。缺一侧卡计0；跨日需在考勤设置另行明确启用匹配的开始日归属方案，并提供明确归属的跨日卡及相邻排班；未匹配或来源不可靠时整批暂停。休息日、节假日按审批与打卡重合时段，不扣工作日排班段。" />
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
