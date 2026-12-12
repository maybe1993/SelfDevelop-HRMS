import { SupplementalCoveragePanel } from '../components/SupplementalCoveragePanel'
import { MonthlyInsuranceChanges } from '../components/MonthlyInsuranceChanges'
import { DeclarationExportButton } from '../components/DeclarationExport'
import { useCurrentPage } from '../utils/use-current-page'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'
import { canViewField } from '../utils/role-access'
import { isWriteResultUnconfirmed, type CurrentUser } from '../api/client'
import { RoleAccessProvider, RoleButton, RoleModal, useRoleConfirm } from '../components/RoleAccess'
/**
 * 社保福利页（HR 端）：参保地政策 → 员工参保 → 月度预览。
 *
 * 易用性设计：
 * - 政策用"常用比例一键填入"模板起底，HR 只改数字，不从零填 18 个字段
 * - 预览把"谁没参保/谁的政策有问题"逐人列出原因——跑之前就知道缺口
 * - 结束参保用确认框说明后果（之后月份算薪会被阻断）
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, App, Card, DatePicker, Form, Input, InputNumber,
  Segmented, Select, Space, Table, Tag, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import {
  insuranceApi,
  type Enrollment,
  type InsurancePreviewRow,
  type SiPolicy,
} from '../api/insurance'

import {
  ErrorState, LoadingSkeleton, PageHeader,
} from '../components/States'

const { Text } = Typography

const KINDS = [
  { kind: 'pension', label: '养老', er: '0.08', erp: '0.16' },
  { kind: 'medical', label: '医疗', er: '0.02', erp: '0.09' },
  { kind: 'unemployment', label: '失业', er: '0.005', erp: '0.005' },
  { kind: 'work_injury', label: '工伤', er: '0', erp: '0.004' },
  { kind: 'maternity', label: '生育', er: '0', erp: '0.008' },
  { kind: 'housing', label: '公积金', er: '0.07', erp: '0.07' },
]

export default function InsurancePage({ user }: { user?: CurrentUser | null }) {
  return <RoleAccessProvider user={user} permission="insurance:write" read="insurance:read"><InsuranceContent amountsVisible={canViewField(user, 'insurance:view_base', 'insurance')} /></RoleAccessProvider>
}

function InsuranceContent({ amountsVisible }: { amountsVisible: boolean }) {
  const isCurrentPage = useCurrentPage()
  const confirmations = useRoleConfirm()
  const [tab, setTab] = useState<string>('preview')
  const [policies, setPolicies] = useState<SiPolicy[]>([])
  const [enrollments, setEnrollments] = useState<Enrollment[]>([])
  const [employees, setEmployees] = useState<StaffOption[]>([])
  const [preview, setPreview] = useState<InsurancePreviewRow[]>([])
  const [period, setPeriod] = useState<string>(() => {
    const d = new Date()
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
  })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [policyModal, setPolicyModal] = useState(false)
  const [editingPolicy, setEditingPolicy] = useState<SiPolicy | null>(null)
  const [enrollModal, setEnrollModal] = useState(false)
  const [policyForm] = Form.useForm()
  const [enrollForm] = Form.useForm()
  const { message: toast } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [pol, enr] = await Promise.all([
        insuranceApi.listPolicies(),
        insuranceApi.listEnrollments(),
      ])
      setPolicies(pol)
      setEnrollments(enr)
      if (tab === 'preview') {
        setPreview(await insuranceApi.previewMonth(period))
      }
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [tab, period])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (enrollModal && employees.length === 0) {
      loadStaffOptions('insurance').then(setEmployees).catch(() => { setEmployees([]); toast.error('人员名单未读完整，请关闭表单后重试。') })
    }
  }, [enrollModal, employees.length, toast])

  /* ---- 政策创建：模板起底 ---- */
  const openPolicyModal = () => {
    policyForm.setFieldsValue({
      rates: KINDS.map((k) => ({
        kind: k.label,
        employee_rate: k.er,
        employer_rate: k.erp,
        base_floor: '4000',
        base_ceiling: '30000',
      })),
    })
    setPolicyModal(true)
  }

  /* W11：政策编辑/删除 */
  const openPolicyEdit = (p: SiPolicy) => {
    setEditingPolicy(p)
    policyForm.setFieldsValue({
      code: p.code, name: p.name, effective_from: dayjs(p.effective_from),
      rates: p.rates.map((r) => ({
        kind: r.kind_label,
        employee_rate: r.employee_rate,
        employer_rate: r.employer_rate,
        base_floor: r.base_floor,
        base_ceiling: r.base_ceiling,
      })),
    })
    setPolicyModal(true)
  }

  const removePolicy = (p: SiPolicy) => {
    confirmations.confirm({
      title: `删除政策「${p.name}」？`,
      content: '被员工参保引用时无法删除，可改为停用。',
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          const res = await insuranceApi.deletePolicy(p.id)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '删除失败')
        }
      },
    })
  }

  const createPolicy = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
    setBusy(true)
    try {
      const rates = (values.rates as Record<string, string>[]).map((r) => {
        const meta = KINDS.find((k) => k.label === r.kind)
        return {
          kind: meta ? meta.kind : String(r.kind),
          employee_rate: String(r.employee_rate),
          employer_rate: String(r.employer_rate),
          base_floor: String(r.base_floor),
          base_ceiling: String(r.base_ceiling),
        }
      })
      let res: { message: string }
      if (editingPolicy) {
        res = await insuranceApi.updatePolicy(editingPolicy.id, {
          name: String(values.name),
          remark: values.remark ? String(values.remark) : undefined,
          rates,
        })
      } else {
        const d = values.effective_from as unknown as { format: (f: string) => string }
        res = await insuranceApi.createPolicy({
          policy: {
            code: String(values.code),
            name: String(values.name),
            effective_from: d.format('YYYY-MM-DD'),
            remark: values.remark ? String(values.remark) : undefined,
          },
          rates,
        })
      }
      toast.success(res.message)
      setPolicyModal(false)
      setEditingPolicy(null)
      policyForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error && e.message.trim() && !isWriteResultUnconfirmed(e) ? e.message
        : '暂时无法确认参保政策是否已保存。请先在“参保地政策”列表按政策名称和生效日期核对，确认这次变更未保存后再试。')
    } finally {
      setBusy(false)
    }
  }

  const createEnrollment = async (values: Record<string, unknown>) => {
    if (!isCurrentPage()) return
    if (!amountsVisible) return
    setBusy(true)
    try {
      const d = values.effective_from as unknown as { format: (f: string) => string }
      const res = await insuranceApi.createEnrollment({
        employee_id: Number(values.employee_id),
        policy_id: Number(values.policy_id),
        effective_from: d.format('YYYY-MM-DD'),
        declared_base: String(values.declared_base),
      })
      toast.success(res.message)
      setEnrollModal(false)
      enrollForm.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  const closeEnrollment = (row: Enrollment) => {
    confirmations.confirm({
      title: `结束「${row.employee_name}」的参保？`,
      content: (
        <Space direction="vertical" size={4}>
          <span>结束日期为今天（{dayjs().format('YYYY-MM-DD')}）。</span>
          <Text type="secondary">
            此操作结束原参保记录。要让五险或公积金从指定月份停缴，请使用「按月变更」。某项缺少有效资料时，需补齐后才能计算工资。
          </Text>
        </Space>
      ),
      okText: '结束参保',
      okButtonProps: { danger: true },
      onOk: async () => {
        setBusy(true)
        try {
          const res = await insuranceApi.closeEnrollment(
            row.id,
            dayjs().format('YYYY-MM-DD'),
          )
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '操作失败')
        } finally {
          setBusy(false)
        }
      },
    })
  }

  const policyColumns: ColumnsType<SiPolicy> = [
    { title: '编码', dataIndex: 'code', width: 100 },
    { title: '名称', dataIndex: 'name', width: 160 },
    { title: '生效日期', dataIndex: 'effective_from', width: 110 },
    {
      title: '险种费率（个人/单位）',
      dataIndex: 'rates',
      render: (_, r) => (
        <Space size={4} wrap>
          {r.rates.map((x) => (
            <Tag key={x.kind}>
              {x.kind_label} {x.employee_rate}/{x.employer_rate}
            </Tag>
          ))}
        </Space>
      ),
    },
    {
      title: '操作', key: 'actions', width: 140,
      render: (_, r) => (
        <Space size={0}>
          <RoleButton size="small" type="link" onClick={() => openPolicyEdit(r)}>编辑</RoleButton>
          <RoleButton size="small" type="link" danger onClick={() => removePolicy(r)}>删除</RoleButton>
        </Space>
      ),
    },
  ]

  const enrollColumns: ColumnsType<Enrollment> = [
    { title: '工号', dataIndex: 'employee_no', width: 90 },
    { title: '姓名', dataIndex: 'employee_name', width: 100 },
    { title: '参保地', dataIndex: 'policy_name', width: 180 },
    { title: '申报基数', dataIndex: 'declared_base', width: 110 },
    {
      title: '区间', key: 'range',
      render: (_, r) =>
        `${r.effective_from} ~ ${r.effective_to ?? '至今'}`,
    },
    {
      title: '操作', width: 100,
      render: (_, r) =>
        r.effective_to === null ? (
          <RoleButton size="small" danger onClick={() => closeEnrollment(r)}>
            结束参保
          </RoleButton>
        ) : (
          <Text type="secondary">已结束</Text>
        ),
    },
  ]

  const previewColumns: ColumnsType<InsurancePreviewRow> = [
    { title: '工号', dataIndex: 'employee_no', width: 90 },
    { title: '姓名', dataIndex: 'employee_name', width: 100 },
    {
      title: '状态', dataIndex: 'ok', width: 80,
      render: (ok: boolean) =>
        ok ? <Tag color="green">正常</Tag> : <Tag color="red">缺配置</Tag>,
    },
    {
      title: '缴费基数', dataIndex: 'base_used',
      render: (v: string | null | undefined, r) => {
        if (!r.ok) return <Text type="danger">{r.problem}</Text>
        if (!amountsVisible || v === '***') return '***'
        if (r.si_base == null && r.hf_base == null) return v == null ? '请核对参保资料' : `¥ ${v}`
        return <Space direction="vertical" size={0}>
          <span>五险申报基数：{r.si_base ?? '待核对'}</span>
          <span>公积金申报基数：{r.hf_base ?? '待核对'}</span>
          {v != null && <span>计算采用的基数：{v}</span>}
        </Space>
      },
    },
    {
      title: '个人五险', dataIndex: 'si_employee',
      render: (v: string | undefined, r) => (r.ok ? `¥ ${v}` : '-'),
    },
    {
      title: '个人公积金', dataIndex: 'hf_employee',
      render: (v: string | undefined, r) => (r.ok ? `¥ ${v}` : '-'),
    },
    {
      title: '单位合计', dataIndex: 'employer_total',
      render: (v: string | undefined, r) => (r.ok ? `¥ ${v}` : '-'),
    },
    {
      title: '参保地', dataIndex: 'policy_name',
      render: (v: string | undefined, r) => (r.ok ? v : '-'),
    },
  ]

  const problemCount = useMemo(
    () => preview.filter((r) => !r.ok).length,
    [preview],
  )
  const totals = useMemo(() => {
    let siE = 0
    let hfE = 0
    let erTotal = 0
    for (const r of preview) {
      if (!r.ok) continue
      if (!amountsVisible || [r.si_employee, r.hf_employee, r.employer_total].some(v => v === '***')) return null
      siE += Number(r.si_employee ?? 0)
      hfE += Number(r.hf_employee ?? 0)
      erTotal += Number(r.employer_total ?? 0)
    }
    return { siE, hfE, erTotal }
  }, [preview, amountsVisible])

  if (loading) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="社保福利" />
        <LoadingSkeleton />
      </div>
    )
  }
  if (error) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="社保福利" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="社保福利"
        description="先维护参保地政策及生效日期，再为员工参保，即可按月预览。计算工资时会使用参保资料；资料缺失时先提示补齐。"
      />

      <Space style={{ marginBottom: 16 }} wrap>
        <Segmented
          value={tab}
          onChange={(v) => setTab(String(v))}
          options={[
            { value: 'preview', label: '月度预览' },
            { value: 'enrollments', label: '员工参保' },
            { value: 'monthly_changes', label: '按月变更' },
            { value: 'commercial', label: '商业保险' },
            { value: 'policies', label: '参保地政策' },
          ]}
        />
        <RoleButton icon={<PlusOutlined />} onClick={openPolicyModal}>
          新建政策版本
        </RoleButton>
        {amountsVisible && <RoleButton icon={<PlusOutlined />} onClick={() => setEnrollModal(true)}>
          员工参保
        </RoleButton>}
        <DeclarationExportButton kind="insurance" period={period} />
        <RoleButton permission="insurance:read" icon={<ReloadOutlined />} onClick={load} />
      </Space>

      {tab === 'commercial' && <SupplementalCoveragePanel />}
      {tab === 'monthly_changes' && <MonthlyInsuranceChanges policies={policies} visible={amountsVisible} />}
      {tab === 'preview' && (
        <Card
          title={`${period} 社保预览`}
          extra={
            <DatePicker
              picker="month"
              defaultValue={dayjs()}
              allowClear={false}
              onChange={(d) => {
                if (d) {
                  setPeriod(d.format('YYYY-MM'))
                  setTab('preview')
                }
              }}
            />
          }
        >
          {!amountsVisible && <Alert type="info" showIcon message="当前账号可查看参保情况，个人基数和金额以“***”显示。如需核对金额，请联系管理员调整角色设置。" style={{ marginBottom: 12 }} />}
          {problemCount > 0 && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={`${problemCount} 名员工缺少参保配置`}
              description="请到「员工参保」或「按月变更」核对五险和公积金，补齐资料后再计算工资。"
            />
          )}
          <Table
            rowKey="employee_id"
            size="small"
            columns={previewColumns}
            dataSource={preview}
            pagination={false}
            summary={() =>
              totals === null ? <Table.Summary.Row><Table.Summary.Cell index={0} colSpan={8}>合计金额：***（当前账号不能查看）</Table.Summary.Cell></Table.Summary.Row> : totals.siE + totals.hfE + totals.erTotal > 0 ? (
                <Table.Summary.Row>
                  <Table.Summary.Cell index={0} colSpan={3}>
                    <Text strong>合计（配置正常的员工）</Text>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={3} />
                  <Table.Summary.Cell index={4}>
                    <Text strong>¥ {totals.siE.toFixed(2)}</Text>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={5}>
                    <Text strong>¥ {totals.hfE.toFixed(2)}</Text>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={6}>
                    <Text strong>¥ {totals.erTotal.toFixed(2)}</Text>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={7} />
                </Table.Summary.Row>
              ) : null
            }
          />
        </Card>
      )}

      {tab === 'enrollments' && (
        <Card title="员工参保">
          <Table
            rowKey="id"
            size="small"
            columns={enrollColumns}
            dataSource={enrollments}
            pagination={false}
            locale={{ emptyText: '还没有参保记录——点上方「员工参保」为员工配置' }}
          />
        </Card>
      )}

      {tab === 'policies' && (
        <Card title="参保地政策">
          <Table
            rowKey="id"
            size="small"
            columns={policyColumns}
            dataSource={policies}
            pagination={false}
            locale={{ emptyText: '还没有参保地政策——先建一条（六个险种都要配）' }}
          />
        </Card>
      )}

      <RoleModal
        title={editingPolicy ? `修改政策：${editingPolicy.name}` : '新建参保地政策版本'}
        open={policyModal}
        onCancel={() => { setPolicyModal(false); setEditingPolicy(null); policyForm.resetFields() }}
        onOk={() => policyForm.submit()}
        confirmLoading={busy}
        okText={editingPolicy ? '保存' : '创建'}
        width={720}
      >
        <Form form={policyForm} layout="vertical" onFinish={createPolicy}>
          <Space size={12}>
            <Form.Item
              name="code"
              label="参保地编码"
              rules={[{ required: !editingPolicy, message: '必填' }]}
              extra={editingPolicy ? '编码与生效日期不可修改' : undefined}
            >
              <Input placeholder="如 SH-2026" disabled={!!editingPolicy} />
            </Form.Item>
            <Form.Item
              name="name"
              label="政策名称"
              rules={[{ required: true, message: '必填' }]}
            >
              <Input placeholder="如 上海 2026 年度" />
            </Form.Item>
            <Form.Item
              name="effective_from"
              label="生效日期"
              rules={[{ required: !editingPolicy, message: '必填' }]}
              initialValue={dayjs()}
            >
              <DatePicker disabled={!!editingPolicy} />
            </Form.Item>
          </Space>
          <Text type="secondary">
            已按常用比例预填，请按当地政策核对修改（比例 0~1，下限≤上限）：
          </Text>
          <Form.List name="rates">
            {(fields) => (
              <>
                {fields.map(({ key, name, ...restField }) => (
                  <Space key={key} size={8} align="baseline">
                    <Form.Item name={[name, 'kind']} {...restField} label="险种">
                      <Input disabled style={{ width: 70 }} />
                    </Form.Item>
                    <Form.Item
                      name={[name, 'employee_rate']}
                      {...restField}
                      label="个人比例"
                      rules={[{ required: true }]}
                    >
                      <InputNumber step={0.001} min={0} max={1} style={{ width: 90 }} />
                    </Form.Item>
                    <Form.Item
                      name={[name, 'employer_rate']}
                      {...restField}
                      label="单位比例"
                      rules={[{ required: true }]}
                    >
                      <InputNumber step={0.001} min={0} max={1} style={{ width: 90 }} />
                    </Form.Item>
                    <Form.Item
                      name={[name, 'base_floor']}
                      {...restField}
                      label="基数下限"
                      rules={[{ required: true }]}
                    >
                      <InputNumber min={1} style={{ width: 100 }} />
                    </Form.Item>
                    <Form.Item
                      name={[name, 'base_ceiling']}
                      {...restField}
                      label="基数上限"
                      rules={[{ required: true }]}
                    >
                      <InputNumber min={1} style={{ width: 100 }} />
                    </Form.Item>
                  </Space>
                ))}
              </>
            )}
          </Form.List>
        </Form>
      </RoleModal>

      <RoleModal
        title="员工参保"
        open={enrollModal && amountsVisible}
        onCancel={() => setEnrollModal(false)}
        onOk={() => enrollForm.submit()}
        confirmLoading={busy}
        okText="建立参保"
      >
        <Form form={enrollForm} layout="vertical" onFinish={createEnrollment}>
          <Form.Item
            name="employee_id"
            label="员工"
            rules={[{ required: true, message: '请选择员工' }]}
          >
            <Select
              showSearch
              optionFilterProp="label"
              options={employees.map((e) => ({
                value: e.id,
                label: `${e.employee_no} ${e.name}`,
              }))}
              placeholder="选择员工"
            />
          </Form.Item>
          <Form.Item
            name="policy_id"
            label="参保地政策"
            rules={[{ required: true, message: '请选择政策' }]}
          >
            <Select
              options={policies.map((p) => ({
                value: p.id,
                label: `${p.name}（自 ${p.effective_from}）`,
              }))}
              placeholder="选择参保地政策版本"
            />
          </Form.Item>
          <Form.Item
            name="effective_from"
            label="参保开始日期"
            rules={[{ required: true, message: '必填' }]}
            initialValue={dayjs()}
          >
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="declared_base"
            label="申报基数（超出上下限会自动按限值计算）"
            rules={[{ required: true, message: '必填' }]}
          >
            <InputNumber min={1} style={{ width: '100%' }} placeholder="如 8000" />
          </Form.Item>
        </Form>
      </RoleModal>
    </div>
  )
}
