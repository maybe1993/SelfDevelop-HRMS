import { ContractReminders } from '../components/ContractReminders'
import { ContractAttachments } from '../components/ContractAttachments'
import { ContractHistory } from '../components/ContractHistory'
import { useCurrentPage } from '../utils/use-current-page'
import { isWriteResultUnconfirmed, type CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm, useRoleAccess } from '../components/RoleAccess'
/**
 * 人事合同管理页（W11 用户反馈①）。
 *
 * - 合同台账：全部合同（含已解除/续签链），状态/性质筛选 + 关键字搜索
 * - 初签：选择员工新建合同（劳动/实习/兼职/劳务/保密/竞业/其他协议）
 * - 续签：基于原合同生成续签记录（编号 -R{n}），连续续签提示无固定期限合规
 * - 到期预警：30 天内到期高亮，与 /hr/contracts/expiring 同口径
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, DatePicker, Descriptions, Drawer, Form, Input, InputNumber,
  Select, Space, Table, Tag, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { hrApi, type ContractRowItem } from '../api/hr'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

const STATUS_META: Record<string, { color: string; text: string }> = {
  active: { color: 'green', text: '生效中' },
  expired: { color: 'red', text: '已到期' },
  expiring: { color: 'orange', text: '即将到期' },
  terminated: { color: 'default', text: '已解除' },
}

const CATEGORY_OPTIONS = [
  { value: 'labor', label: '劳动合同（初签）' },
  { value: 'labor_renewal', label: '劳动合同（续签）' },
  { value: 'intern', label: '实习协议' },
  { value: 'part_time', label: '兼职协议' },
  { value: 'labor_service', label: '劳务协议' },
  { value: 'confidentiality', label: '保密协议' },
  { value: 'non_compete', label: '竞业限制协议' },
  { value: 'other', label: '其他协议' },
]

interface ContractRow extends ContractRowItem {}

export default function ContractManagePage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="employee:write" read="employee:read"><ContractManageContent user={user} /></RoleAccessProvider>
}

function ContractManageContent({ user }: { user?: CurrentUser | null }) {
  const isCurrentPage = useCurrentPage()
  const confirmations = useRoleConfirm()
  const access = useRoleAccess()
  const hasOriginalAccess = access.can('employee:contract_attachment_read')
  const missingOriginalFields = [
    [user?.field_visibility?.['employee:view_identity']?.personnel === 'visible', '身份证件'],
    [access.canView('employee:view_contact', 'personnel'), '联系方式'],
    [access.canView('employee:view_dates', 'personnel'), '个人日期'],
    [access.canView('payroll:view_amount', 'payroll'), '工资金额'],
  ].filter(([visible]) => !visible).map(([, label]) => label)
  const canViewOriginal = hasOriginalAccess && missingOriginalFields.length === 0
  const canUploadOriginal = access.can('employee:write') && access.can('employee:contract_attachment_upload')
  const canViewRemark = access.canView('employee:view_other_sensitive', 'personnel')
  const [rows, setRows] = useState<ContractRow[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [page, setPage] = useState(1)
  const lastQuery = useRef(0)
  const [keyword, setKeyword] = useState('')
  const [status, setStatus] = useState<string | undefined>()
  const [category, setCategory] = useState<string | undefined>()

  const [createModal, setCreateModal] = useState(false)
  const [renewRow, setRenewRow] = useState<ContractRow | null>(null)
  const [detailRow, setDetailRow] = useState<ContractRow | null>(null)
  const [employees, setEmployees] = useState<StaffOption[]>()
  const [employeeListFailed, setEmployeeListFailed] = useState(false)
  const [employeeListAttempt, setEmployeeListAttempt] = useState(0)

  const [createForm] = Form.useForm()
  const [renewForm] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    const query = ++lastQuery.current
    setLoading(true)
    setError(null)
    try {
      const qs = new URLSearchParams()
      if (keyword) qs.set('keyword', keyword)
      if (status) qs.set('status', status)
      if (category) qs.set('category', category)
      qs.set('page', String(page))
      qs.set('page_size', '100')
      const res: { total: number; items: ContractRow[] } = await hrApi.listContracts(qs.toString())
      if (query !== lastQuery.current) return
      if (page > 1 && (page - 1) * 100 >= res.total) {
        setPage(Math.max(1, Math.ceil(res.total / 100)))
        return
      }
      setRows(res.items)
      setTotal(res.total)
    } catch (e) {
      if (query === lastQuery.current) setError(e)
    } finally {
      if (query === lastQuery.current) setLoading(false)
    }
  }, [page, keyword, status, category])

  useEffect(() => {
    void load()
    return () => { lastQuery.current += 1 }
  }, [load])

  useEffect(() => {
    if (!createModal) return
    let current = true
    loadStaffOptions('contract').then(
      items => { if (current) setEmployees(items) },
      () => { if (current) setEmployeeListFailed(true) },
    )
    return () => { current = false }
  }, [createModal, employeeListAttempt])

  const createContract = async (values: Record<string, unknown>) => {
    if (!isCurrentPage() || !employees?.some(employee => employee.id === values.employee_id)) return
    setBusy(true)
    try {
      const empId = Number(values.employee_id)
      const res = await hrApi.createContract(empId, {
        contract_no: String(values.contract_no),
        start_date: (values.start_date as dayjs.Dayjs).format('YYYY-MM-DD'),
        end_date: values.end_date ? (values.end_date as dayjs.Dayjs).format('YYYY-MM-DD') : null,
        contract_type: values.end_date ? 'fixed_term' : 'open_ended',
        contract_category: String(values.contract_category ?? 'labor'),
        signed_date: values.signed_date
          ? (values.signed_date as dayjs.Dayjs).format('YYYY-MM-DD') : undefined,
        probation_months: values.probation_months != null
          ? Number(values.probation_months) : undefined,
      })
      toast.success(res.message)
      setCreateModal(false)
      createForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error && e.message.trim() && !isWriteResultUnconfirmed(e) ? e.message
        : '暂时无法确认新合同是否已保存。请先在人事合同管理页按合同编号核对，确认未保存后再试。')
    } finally {
      setBusy(false)
    }
  }

  const submitRenew = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
    if (!renewRow) return
    setBusy(true)
    try {
      const res = await hrApi.renewContract(renewRow.id, {
        start_date: (values.start_date as dayjs.Dayjs).format('YYYY-MM-DD'),
        end_date: values.end_date ? (values.end_date as dayjs.Dayjs).format('YYYY-MM-DD') : null,
        signed_date: values.signed_date
          ? (values.signed_date as dayjs.Dayjs).format('YYYY-MM-DD') : undefined,
        probation_months: values.probation_months != null
          ? Number(values.probation_months) : undefined,
        remark: values.remark ? String(values.remark) : undefined,
      })
      toast.success(res.message)
      setRenewRow(null)
      renewForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '续签失败')
    } finally {
      setBusy(false)
    }
  }

  const terminate = (r: ContractRow) => {
    confirmations.confirm({
      title: `解除合同「${r.contract_no}」？`,
      content: '解除后保留历史记录，不再产生到期预警。',
      okText: '解除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const res = await hrApi.terminateContract(r.id, {})
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '操作失败')
        }
      },
    })
  }

  const columns: ColumnsType<ContractRow> = [
    { title: '员工', dataIndex: 'employee_name', width: 90,
      render: (v: string, r) => (
        <Space size={4}>
          <Text strong>{v}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.employee_no}</Text>
        </Space>
      ) },
    { title: '合同编号', dataIndex: 'contract_no', width: 150 },
    {
      title: '性质', dataIndex: 'contract_category_label', width: 140,
      render: (v: string, r) => (
        <Tag color={r.contract_category === 'labor' ? 'blue'
          : r.contract_category === 'labor_renewal' ? 'geekblue' : 'default'}>{v}</Tag>
      ),
    },
    { title: '签订日期', dataIndex: 'signed_date', width: 110,
      render: (v: string | null) => v ?? '-' },
    { title: '期限', key: 'term', width: 200,
      render: (_, r) => `${r.start_date} ~ ${r.end_date ?? '无固定期限'}` },
    {
      title: '到期', dataIndex: 'days_left', width: 110,
      render: (v: number | null, r) => {
        if (r.terminated) return <Tag>已解除</Tag>
        if (v == null) return <Tag color="green">无固定期限</Tag>
        if (v < 0) return <Tag color="red">已过期 {-v} 天</Tag>
        if (v <= 30) return <Tag color="orange">还剩 {v} 天</Tag>
        return `${v} 天`
      },
    },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) => {
        const m = STATUS_META[s] ?? { color: 'default', text: s }
        return <Tag color={m.color}>{m.text}</Tag>
      },
    },
    {
      title: '操作', key: 'actions', width: 200,
      render: (_, r) => (
        <Space size={0}>
          <RoleButton permission="employee:read" size="small" type="link" onClick={() => setDetailRow(r)}>详情</RoleButton>
          {!r.terminated && (
            <RoleButton size="small" type="link" onClick={() => {
              setRenewRow(r)
              renewForm.setFieldsValue({
                start_date: r.end_date ? dayjs(r.end_date).add(1, 'day') : dayjs(),
              })
            }}>续签</RoleButton>
          )}
          {!r.terminated && (
            <RoleButton size="small" type="link" danger onClick={() => terminate(r)}>解除</RoleButton>
          )}
        </Space>
      ),
    },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader title="人事合同管理" description="劳动合同初签/续签、实习/兼职/劳务/保密/竞业等协议的台账与到期预警。" />
      <ContractReminders />
      {error != null && <ErrorState error={error} onRetry={() => void load()} />}
      {error == null && (
        <>
          <Space style={{ marginBottom: 16 }} wrap>
            <Input.Search
              placeholder="搜索姓名/合同编号"
              allowClear
              style={{ width: 220 }}
              onSearch={(v) => { setPage(1); setKeyword(v) }}
            />
            <Select
              placeholder="状态" allowClear style={{ width: 130 }}
              options={[
                { value: 'active', label: '生效中' },
                { value: 'expiring', label: '即将到期' },
                { value: 'expired', label: '已到期' },
                { value: 'terminated', label: '已解除' },
              ]}
              onChange={(v) => { setPage(1); setStatus(v) }}
            />
            <Select
              placeholder="合同性质" allowClear style={{ width: 170 }}
              options={CATEGORY_OPTIONS}
              onChange={(v) => { setPage(1); setCategory(v) }}
            />
            <RoleButton permission="employee:read" icon={<ReloadOutlined />} onClick={() => void load()} />
            <RoleButton type="primary" icon={<PlusOutlined />} onClick={() => {
              setEmployees(undefined)
              setEmployeeListFailed(false)
              createForm.setFieldValue('employee_id', undefined)
              setCreateModal(true)
            }}>
              新建合同
            </RoleButton>
          </Space>
          {loading ? <LoadingSkeleton /> : (
            <Table
              rowKey="id"
              size="small"
              columns={columns}
              dataSource={rows}
              pagination={{ total, current: page, onChange: setPage, showSizeChanger: false, pageSize: 100, showTotal: (t) => `共 ${t} 份合同` }}
              locale={{ emptyText: '没有找到符合条件的合同。' }}
            />
          )}
        </>
      )}

      {/* 新建合同 */}
      <RoleModal
        title="新建合同（初签/新签协议）"
        open={createModal}
        onCancel={() => setCreateModal(false)}
        onOk={() => createForm.submit()}
        okButtonProps={{ disabled: !employees?.length }}
        confirmLoading={busy}
        okText="创建"
        width={560}
      >
        {employeeListFailed && <Alert type="warning" showIcon message="员工名单未能读全，请重新加载。"
          action={<RoleButton size="small" onClick={() => {
            setEmployeeListFailed(false)
            setEmployeeListAttempt(attempt => attempt + 1)
          }}>重新加载名单</RoleButton>} />}
        {employees?.length === 0 && <Alert type="info" showIcon message="你负责的范围内暂时没有可选员工。" />}
        <Form form={createForm} layout="vertical" onFinish={createContract}>
          <Form.Item name="employee_id" label="员工" rules={[{ required: true, message: '请选择员工' }]}>
            <Select
              showSearch optionFilterProp="label"
              loading={!employees && !employeeListFailed} disabled={!employees?.length}
              options={employees?.map((e) => ({ value: e.id, label: `${e.name} (${e.employee_no})` }))}
              placeholder="选择员工"
            />
          </Form.Item>
          <Space size={12}>
            <Form.Item name="contract_no" label="合同编号" rules={[{ required: true, message: '必填' }]}>
              <Input placeholder="HT-2026-001" />
            </Form.Item>
            <Form.Item name="contract_category" label="合同/协议性质" initialValue="labor">
              <Select style={{ width: 190 }} options={CATEGORY_OPTIONS} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="start_date" label="起始日期" rules={[{ required: true, message: '必填' }]}>
              <DatePicker />
            </Form.Item>
            <Form.Item
              name="end_date" label="到期日期"
              extra="留空 = 无固定期限（不产生到期预警）"
            >
              <DatePicker />
            </Form.Item>
            <Form.Item name="signed_date" label="签订日期">
              <DatePicker />
            </Form.Item>
          </Space>
          <Form.Item name="probation_months" label="试用期（月）">
            <InputNumber min={0} max={72} style={{ width: 120 }} />
          </Form.Item>
        </Form>
      </RoleModal>

      {/* 续签 */}
      <RoleModal
        title={renewRow ? `续签合同：${renewRow.employee_name} / ${renewRow.contract_no}` : ''}
        open={renewRow != null}
        onCancel={() => setRenewRow(null)}
        onOk={() => renewForm.submit()}
        confirmLoading={busy}
        okText="生成续签合同"
        width={520}
      >
        {renewRow && (
          <Alert
            type="info" showIcon style={{ marginBottom: 12 }}
            message={`原合同 ${renewRow.start_date} ~ ${renewRow.end_date ?? '无固定期限'}，已续签 ${renewRow.renewal_count} 次。续签将生成新合同（编号 -R${renewRow.renewal_count + 1}），原合同保留。`}
          />
        )}
        <Form form={renewForm} layout="vertical" onFinish={submitRenew}>
          <Space size={12}>
            <Form.Item name="start_date" label="续签起始" rules={[{ required: true, message: '必填' }]}>
              <DatePicker />
            </Form.Item>
            <Form.Item name="end_date" label="续签到期" extra="留空 = 无固定期限">
              <DatePicker />
            </Form.Item>
            <Form.Item name="signed_date" label="签订日期">
              <DatePicker defaultValue={dayjs()} />
            </Form.Item>
          </Space>
          <Form.Item name="probation_months" label="试用期（月，通常续签不再约定）">
            <InputNumber min={0} max={72} style={{ width: 120 }} />
          </Form.Item>
          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </RoleModal>

      {/* 详情抽屉 */}
      <Drawer
        title={detailRow ? `合同详情：${detailRow.contract_no}` : ''}
        open={detailRow != null}
        onClose={() => setDetailRow(null)}
        width={420}
      >
        {detailRow && (
          <Descriptions column={1} size="small" bordered>
            <Descriptions.Item label="员工">{detailRow.employee_name}（{detailRow.employee_no}）</Descriptions.Item>
            <Descriptions.Item label="合同编号">{detailRow.contract_no}</Descriptions.Item>
            <Descriptions.Item label="性质">{detailRow.contract_category_label}</Descriptions.Item>
            <Descriptions.Item label="期限类型">
              {detailRow.contract_type === 'open_ended' ? '无固定期限' : '固定期限'}
            </Descriptions.Item>
            <Descriptions.Item label="签订日期">{detailRow.signed_date ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="起始">{detailRow.start_date}</Descriptions.Item>
            <Descriptions.Item label="到期">{detailRow.end_date ?? '无固定期限'}</Descriptions.Item>
            <Descriptions.Item label="试用期">{detailRow.probation_months ?? 0} 个月</Descriptions.Item>
            <Descriptions.Item label="续签次数">{detailRow.renewal_count} 次</Descriptions.Item>
            <Descriptions.Item label="状态">
              {(STATUS_META[detailRow.status] ?? { text: detailRow.status }).text}
              {detailRow.terminated && detailRow.terminated_date
                ? `（${detailRow.terminated_date} 解除）` : ''}
            </Descriptions.Item>
            <Descriptions.Item label="备注">{!canViewRemark || detailRow.remark === '***' ? '已隐藏' : detailRow.remark ?? '-'}</Descriptions.Item>
          </Descriptions>
        )}
        {detailRow && hasOriginalAccess && <p>查看整份合同需要“查看合同原件”权限，并能完整查看身份证件、联系方式、个人日期和工资金额。
          {missingOriginalFields.length > 0 && '你还缺少以下内容的完整查看权限：' + missingOriginalFields.join('、') + '。'}</p>}
        {detailRow && canViewOriginal && <ContractAttachments key={'file-' + detailRow.id} contractId={detailRow.id}
          contractNo={detailRow.contract_no} allowUpload={canUploadOriginal} />}
        {detailRow && <ContractHistory key={detailRow.id} contractId={detailRow.id} />}
      </Drawer>
    </div>
  )
}
