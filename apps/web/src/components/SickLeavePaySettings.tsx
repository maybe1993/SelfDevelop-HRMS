import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Form, Input, Select, Space, Table } from 'antd'
import { ApiError, isWriteResultUnconfirmed } from '../api/client'
import { sickLeavePayApi, type Assessment, type DurationMode, type Page, type Rule, type SickLeaveBand, type Version } from '../api/sick-leave-pay'
import { RoleModal, useRoleAccess } from './RoleAccess'
import { ErrorState } from './States'
import { useCurrentPage } from '../utils/use-current-page'

export const SICK_LEAVE_RULE_MANAGE = 'payroll:sick_leave_rule_manage'
export const SICK_LEAVE_ASSESS = 'payroll:sick_leave_assess'

const durationNames: Record<DurationMode, string> = {
  continuous: '单次连续病假',
  calendar_year: '自然年累计病假',
  none: '不分时长',
}
const months = /^\d{1,10}$/
const durationDays = /^\d{1,6}(\.\d{1,6})?$/
const percent = /^\d{1,8}(\.\d{1,4})?$/
const yuan = /^\d{1,12}(\.\d{1,2})?$/
const dateRules = [{ required: true, message: '请选择生效日期。' }]
const reasonRules = [{ required: true, whitespace: true, message: '请填写原因。' }]
const monthRules = [{ required: true, pattern: months, message: '请填写非负整数月数。' }, {
  validator: (_rule: unknown, value: string) => Number(value) > 2147483647
    ? Promise.reject(new Error('整月数过大，请核对。')) : Promise.resolve(),
}]

function usePages<T>(loadPage: (offset: number) => Promise<Page<T>>) {
  const [rows, setRows] = useState<T[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [more, setMore] = useState(false)
  const request = useRef(0)
  const nextOffset = useRef(0)
  const read = useCallback(async (append = false) => {
    const id = ++request.current
    const offset = append ? nextOffset.current : 0
    if (!append) { setRows([]); setMore(false) }
    setLoading(true); setError(null)
    try {
      const page = await loadPage(offset)
      if (id !== request.current) return
      nextOffset.current = offset + page.items.length
      setRows(previous => append ? [...previous, ...page.items] : page.items)
      setMore(page.has_more)
    } catch (e) {
      if (id === request.current) setError(e)
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [loadPage])
  useEffect(() => {
    void read()
    return () => { request.current++ }
  }, [read])
  return { rows, loading, error, more, read }
}

type VersionForm = { effective_from: string; reason: string }
type Edit<T> = { previous?: T }

function useVersionEditor<T extends Version>(permission: string, rows: T[], refresh: () => void) {
  const access = useRoleAccess()
  const alive = useCurrentPage()
  const { message } = App.useApp()
  const [edit, setEdit] = useState<Edit<T>>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [needsRead, setNeedsRead] = useState(false)
  const saving = useRef(false)
  function open(previous?: T) { setEdit({ previous }); setError(''); setNeedsRead(false) }
  function close() { if (!saving.current) setEdit(undefined) }
  function latest(row: T) {
    return rows.find(item => item.effective_from === row.effective_from)?.id === row.id
  }
  async function save(values: VersionForm, send: (version: number | null) => Promise<unknown>) {
    if (!alive() || !access.can(permission) || !edit || saving.current || needsRead) return
    const target = rows.find(item => item.effective_from === values.effective_from)
    if ((edit.previous && (edit.previous.effective_from !== values.effective_from || !latest(edit.previous)))
      || (!edit.previous && target)) {
      setError('这一天已有版本。请关闭窗口，在记录中选择“同日更正”。')
      return
    }
    saving.current = true
    setBusy(true); setError('')
    try {
      await send(edit.previous?.id ?? null)
      if (alive()) {
        message.success('已保存病假工资资料，过去的版本仍可查看。')
        setEdit(undefined)
        refresh()
      }
    } catch (e) {
      if (!alive()) return
      const unconfirmed = isWriteResultUnconfirmed(e)
      const versionChanged = e instanceof ApiError && e.status === 409
        && e.rawMessage.includes('同一生效日已有新的病假工资资料')
      if (unconfirmed || versionChanged) {
        setNeedsRead(true)
        refresh()
      }
      setError(unconfirmed ? '暂时无法确认是否保存。请关闭窗口，重新读取记录后再处理。'
        : e instanceof Error ? e.message : '暂时无法保存，请核对后再试。')
    } finally {
      saving.current = false
      if (alive()) setBusy(false)
    }
  }
  return { edit, busy, error, needsRead, open, close, latest, save }
}

function versionLabel(version: Version, latest: boolean) {
  return `第 ${version.version} 版 · ${latest ? '该日最新版' : '旧版'}`
}

function PageControls<T>({ data, label }: { data: ReturnType<typeof usePages<T>>; label: string }) {
  return <Space wrap>
    <Button disabled={data.loading} onClick={() => void data.read()}>重新读取{label}</Button>
    {data.more && <Button loading={data.loading} onClick={() => void data.read(true)}>加载更多{label}</Button>}
  </Space>
}

type BandFields = {
  service_from_months: string
  service_to_months?: string
  duration_from_days: string
  duration_to_days?: string
  pay_percent: string
}
type RuleForm = VersionForm & { duration_mode: DurationMode; bands: BandFields[] }
type AssessmentForm = VersionForm & { service_months: string; monthly_base: string; source: string }
const emptyBand = { service_from_months: '0', duration_from_days: '0' }

function bandFields(band: SickLeaveBand): BandFields {
  return { ...band, service_from_months: String(band.service_from_months),
    service_to_months: band.service_to_months == null ? undefined : String(band.service_to_months),
    duration_to_days: band.duration_to_days ?? undefined }
}

function bandInput(band: BandFields, mode: DurationMode): SickLeaveBand {
  return {
    service_from_months: Number(band.service_from_months),
    service_to_months: band.service_to_months ? Number(band.service_to_months) : null,
    duration_from_days: mode === 'none' ? '0' : band.duration_from_days,
    duration_to_days: mode === 'none' ? null : band.duration_to_days || null,
    pay_percent: band.pay_percent,
  }
}

export function SickLeaveRegionSettings() {
  const regions = usePages(sickLeavePayApi.regions)
  const [selected, setSelected] = useState<string>()
  const region = regions.rows.find(row => row.code === selected)
  return <Card title="按参保地设置病假工资">
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert type="info" showIcon message="算薪时使用病假当天生效的参保地规则。"
        description="规则保留历史版本。工资方案须单列允许负数的病假工资差额收入项，公式直接使用“病假工资差额”。" />
      <Space wrap>
        <Select aria-label="社保参保地" placeholder="请选择社保参保地" showSearch optionFilterProp="label"
          loading={regions.loading} value={region?.code} onChange={setSelected} style={{ minWidth: 240 }}
          options={regions.rows.map(row => ({ value: row.code, label: `${row.name}（${row.code}）` }))} />
        <PageControls data={regions} label="参保地" />
      </Space>
      {regions.error ? <ErrorState error={regions.error} /> : !regions.loading && regions.rows.length === 0
        ? <p>还没有参保地，请先在社保设置中维护。</p> : null}
      {region && <RegionRules key={region.code} region={region.code} />}
    </Space>
  </Card>
}

function RegionRules({ region }: { region: string }) {
  const page = usePages(useCallback((offset: number) => sickLeavePayApi.rules(region, offset), [region]))
  const editor = useVersionEditor(SICK_LEAVE_RULE_MANAGE, page.rows, () => void page.read())
  const [form] = Form.useForm<RuleForm>()
  const durationMode = Form.useWatch('duration_mode', form)
  function open(previous?: Rule) {
    form.resetFields()
    form.setFieldsValue({ effective_from: previous?.effective_from, reason: '',
      duration_mode: previous?.duration_mode ?? 'none',
      bands: previous ? previous.bands.map(bandFields) : [emptyBand] })
    editor.open(previous)
  }
  function submit(values: RuleForm) {
    void editor.save(values, expected_version_id => sickLeavePayApi.saveRule({
      policy_code: region, effective_from: values.effective_from, duration_mode: values.duration_mode,
      bands: values.bands.map(band => bandInput(band, values.duration_mode)), reason: values.reason.trim(), expected_version_id,
    }))
  }
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Space wrap>
      <Button type="primary" disabled={page.loading || !!page.error} onClick={() => open()}>新增病假工资规则</Button>
      <PageControls data={page} label="规则" />
    </Space>
    {page.error ? <ErrorState error={page.error} /> : <Table<Rule> rowKey="id" loading={page.loading}
      dataSource={page.rows} pagination={false} scroll={{ x: 650 }} locale={{ emptyText: '这个参保地还没有病假工资规则' }}
      columns={[
        { title: '生效日期', dataIndex: 'effective_from' },
        { title: '版本', render: (_, row) => versionLabel(row, editor.latest(row)) },
        { title: '时长口径', render: (_, row) => durationNames[row.duration_mode] },
        { title: '分档', render: (_, row) => row.bands.map((band, index) => <div key={index}>
          工龄 {band.service_from_months}–{band.service_to_months ?? '不限'} 月
          {row.duration_mode !== 'none' && `，病假 ${band.duration_from_days}–${band.duration_to_days ?? '不限'} 天`}
          ，支付 {band.pay_percent}%
        </div>) },
        { title: '原因', dataIndex: 'reason' },
        { title: '操作', render: (_, row) => editor.latest(row) &&
          <Button disabled={page.loading} onClick={() => open(row)}>同日更正规则</Button> },
      ]} />}
    <RoleModal forceRender width={720} permission={SICK_LEAVE_RULE_MANAGE} open={!!editor.edit}
      title={editor.edit?.previous ? '同日更正病假工资规则' : '新增病假工资规则'}
      onOk={() => form.submit()} onCancel={editor.close} okText="保存规则"
      confirmLoading={editor.busy} okButtonProps={{ disabled: editor.needsRead }}
      cancelButtonProps={{ disabled: editor.busy }} closable={!editor.busy} maskClosable={!editor.busy}>
      {editor.error && <Alert type="error" showIcon message={editor.error} />}
      <Form form={form} layout="vertical" onFinish={submit} disabled={editor.busy}>
        <Form.Item name="effective_from" label="生效日期" rules={dateRules}>
          <Input type="date" disabled={editor.busy || !!editor.edit?.previous} />
        </Form.Item>
        <Form.Item name="duration_mode" label="病假时长口径" rules={[{ required: true, message: '请选择时长口径。' }]}>
          <Select options={Object.entries(durationNames).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <p>每档下限含本数，上限不含本数。上限留空表示不限。支付比例用百分数填写，例如 80 代表 80%。</p>
        <Form.List name="bands">
          {(fields, { add, remove }) => <>
            {fields.map(field => <Card size="small" key={field.key} title={`第 ${field.name + 1} 档`}
              extra={<Button disabled={fields.length <= 1} onClick={() => remove(field.name)}>删除第 {field.name + 1} 档</Button>}>
              <Form.Item name={[field.name, 'service_from_months']} label="工龄下限（整月）" rules={monthRules}><Input inputMode="numeric" /></Form.Item>
              <Form.Item name={[field.name, 'service_to_months']} label="工龄上限（整月，可留空）"
                rules={[{ pattern: months, message: '请填写整数月数。' }, monthRules[1]]}><Input inputMode="numeric" /></Form.Item>
              {durationMode !== 'none' && <>
                <Form.Item name={[field.name, 'duration_from_days']} label="病假时长下限（天）"
                  rules={[{ required: true, pattern: durationDays, message: '请填写非负天数，最多六位小数。' }]}><Input inputMode="decimal" /></Form.Item>
                <Form.Item name={[field.name, 'duration_to_days']} label="病假时长上限（天，可留空）"
                  rules={[{ pattern: durationDays, message: '请填写非负天数，最多六位小数。' }]}><Input inputMode="decimal" /></Form.Item>
              </>}
              <Form.Item name={[field.name, 'pay_percent']} label="支付比例（%）"
                rules={[{ required: true, pattern: percent, message: '请填写非负百分数，最多四位小数。' }]}><Input inputMode="decimal" suffix="%" /></Form.Item>
            </Card>)}
            <Button disabled={fields.length >= 100} onClick={() => add(emptyBand)}>添加分档</Button>
          </>}
        </Form.List>
        <Form.Item name="reason" label="维护原因" rules={reasonRules}><Input.TextArea maxLength={500} /></Form.Item>
      </Form>
    </RoleModal>
  </Space>
}

export function SickLeaveEmployeeAssessment({ employee }: { employee: number }) {
  const page = usePages(useCallback((offset: number) => sickLeavePayApi.assessments(employee, offset), [employee]))
  const editor = useVersionEditor(SICK_LEAVE_ASSESS, page.rows, () => void page.read())
  const [form] = Form.useForm<AssessmentForm>()
  function open(previous?: Assessment) {
    form.resetFields()
    form.setFieldsValue({ effective_from: previous?.effective_from, reason: '',
      service_months: previous ? String(previous.service_months) : undefined,
      monthly_base: previous?.monthly_base, source: previous?.source })
    editor.open(previous)
  }
  function submit(values: AssessmentForm) {
    void editor.save(values, expected_version_id => sickLeavePayApi.saveAssessment(employee, {
      effective_from: values.effective_from, service_months: Number(values.service_months),
      monthly_base: values.monthly_base, source: values.source.trim(), reason: values.reason.trim(), expected_version_id,
    }))
  }
  return <Card title="员工病假工资核定">
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert type="info" showIcon message="病假当天缺少适用的工龄或病假月工资基数时，请先由薪资专员核定。"
        description={<>
          <div>试算发现有待核对的病假时，请在工资明细逐日确认原方案已计入的金额。</div>
          <div>保存后用原方案、月份和人员重新试算。系统只计病假应付与原方案已计入金额的差额，核对后再锁定。</div>
          <div>已锁定工资保留原金额和当时的病假依据。确需重算时，请在工资明细核对能否按人重开。</div>
        </>} />
      <Space wrap>
        <Button type="primary" disabled={page.loading || !!page.error} onClick={() => open()}>新增病假工资核定</Button>
        <PageControls data={page} label="核定记录" />
      </Space>
      {page.error ? <ErrorState error={page.error} /> : <Table<Assessment> rowKey="id" loading={page.loading}
        dataSource={page.rows} pagination={false} scroll={{ x: 720 }} locale={{ emptyText: '该员工还没有病假工资核定' }}
        columns={[
          { title: '生效日期', dataIndex: 'effective_from' },
          { title: '版本', render: (_, row) => versionLabel(row, editor.latest(row)) },
          { title: '工龄（整月）', dataIndex: 'service_months' },
          { title: '月工资基数（元）', dataIndex: 'monthly_base' },
          { title: '核定依据', dataIndex: 'source' },
          { title: '原因', dataIndex: 'reason' },
          { title: '操作', render: (_, row) => editor.latest(row) &&
            <Button disabled={page.loading} onClick={() => open(row)}>同日更正核定</Button> },
        ]} />}
      <RoleModal forceRender permission={SICK_LEAVE_ASSESS} open={!!editor.edit}
        title={editor.edit?.previous ? '同日更正员工病假工资核定' : '新增员工病假工资核定'}
        onOk={() => form.submit()} onCancel={editor.close} okText="保存核定"
        confirmLoading={editor.busy} okButtonProps={{ disabled: editor.needsRead }}
        cancelButtonProps={{ disabled: editor.busy }} closable={!editor.busy} maskClosable={!editor.busy}>
        {editor.error && <Alert type="error" showIcon message={editor.error} />}
        <Form form={form} layout="vertical" onFinish={submit} disabled={editor.busy}>
          <Form.Item name="effective_from" label="生效日期" rules={dateRules}><Input type="date" disabled={editor.busy || !!editor.edit?.previous} /></Form.Item>
          <Form.Item name="service_months" label="核定工龄（整月）" rules={monthRules}><Input inputMode="numeric" /></Form.Item>
          <Form.Item name="monthly_base" label="病假月工资基数（元）"
            rules={[{ required: true, pattern: yuan, message: '请填写非负金额，最多两位小数。' }]}><Input inputMode="decimal" /></Form.Item>
          <Form.Item name="source" label="工龄和基数的核定依据" rules={[{ required: true, whitespace: true, message: '请填写工龄和基数的核定依据。' }]}><Input.TextArea maxLength={500} /></Form.Item>
          <Form.Item name="reason" label="核定原因" rules={reasonRules}><Input.TextArea maxLength={500} /></Form.Item>
        </Form>
      </RoleModal>
    </Space>
  </Card>
}
