/**
 * 加班规则管理页（W13 用户反馈⑨）：多场景加班规则独立管理。
 *
 * 每条规则描述一个加班场景（工作日延时/休息日/法定节假日）：
 * 起算分钟、取整粒度、计酬方式（加班费/转调休/两者）、倍率与调休换算比例。
 * 与假期类型的「调休」联动：pay_mode 含 compensatory 时加班可转调休额度。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Table, Tag,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import {
  schedulingApi, type OvertimeRuleRow,
} from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const RULE_TYPE: Record<string, { text: string; color: string }> = {
  workday: { text: '工作日延时', color: 'blue' },
  restday: { text: '休息日加班', color: 'orange' },
  holiday: { text: '法定节假日加班', color: 'red' },
}

const PAY_MODE: Record<string, string> = {
  ot_pay: '付加班费',
  compensatory: '转调休',
  both: '加班费 + 调休',
}

export default function OvertimeRulePage() {
  const [rows, setRows] = useState<OvertimeRuleRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<OvertimeRuleRow | null>(null)
  const [form] = Form.useForm()
  const { message: toast, modal } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setRows(await schedulingApi.overtimeRules())
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const openCreate = () => {
    setEditing(null)
    form.resetFields()
    form.setFieldsValue({
      rule_type: 'workday', min_minutes: 30, round_minutes: 30,
      pay_mode: 'ot_pay', ratio: 1.5, compensatory_ratio: 1, need_approval: true,
    })
    setModalOpen(true)
  }

  const openEdit = (r: OvertimeRuleRow) => {
    setEditing(r)
    form.setFieldsValue(r)
    setModalOpen(true)
  }

  const submit = async () => {
    try {
      const v = await form.validateFields()
      setBusy(true)
      const body = {
        code: String(v.code),
        name: String(v.name),
        rule_type: String(v.rule_type),
        min_minutes: Number(v.min_minutes),
        round_minutes: Number(v.round_minutes),
        pay_mode: String(v.pay_mode),
        ratio: Number(v.ratio),
        compensatory_ratio: Number(v.compensatory_ratio),
        need_approval: !!v.need_approval,
        max_minutes_per_month: Number(v.max_minutes_per_month ?? 0),
        remark: v.remark ? String(v.remark) : undefined,
      }
      const res = editing
        ? await schedulingApi.updateOvertimeRule(editing.id, body)
        : await schedulingApi.createOvertimeRule(body)
      toast.success(res.message)
      setModalOpen(false)
      setEditing(null)
      await load()
    } catch (e) {
      if (e instanceof Error) toast.error(e.message)
    } finally {
      setBusy(false)
    }
  }

  const disable = (r: OvertimeRuleRow) => {
    modal.confirm({
      title: `停用加班规则「${r.name}」？`,
      content: '停用后不再生效（不物理删除）。',
      okText: '停用', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          await schedulingApi.disableOvertimeRule(r.id)
          toast.success('已停用')
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '操作失败')
        }
      },
    })
  }

  const columns: ColumnsType<OvertimeRuleRow> = [
    { title: '编码', dataIndex: 'code', width: 110 },
    { title: '名称', dataIndex: 'name', width: 150 },
    { title: '场景', dataIndex: 'rule_type', width: 130,
      render: (t: string) => {
        const m = RULE_TYPE[t] ?? { text: t, color: 'default' }
        return <Tag color={m.color}>{m.text}</Tag>
      } },
    { title: '起算', key: 'min', width: 80, align: 'right',
      render: (_, r) => `${r.min_minutes} 分` },
    { title: '取整', key: 'round', width: 80, align: 'right',
      render: (_, r) => `${r.round_minutes} 分` },
    { title: '计酬方式', dataIndex: 'pay_mode', width: 120,
      render: (m: string) => PAY_MODE[m] ?? m },
    { title: '加班费倍率', dataIndex: 'ratio', width: 100, align: 'right',
      render: (v: number) => (v ? `${v} 倍` : '-') },
    { title: '转调休比例', dataIndex: 'compensatory_ratio', width: 100, align: 'right',
      render: (v: number) => (v ? `1:${v}` : '-') },
    { title: '月上限', dataIndex: 'max_minutes_per_month', width: 90, align: 'right',
      render: (v: number) => (v ? `${(v / 60).toFixed(v % 60 === 0 ? 0 : 1)} 小时` : '不限') },
    { title: '需审批', dataIndex: 'need_approval', width: 80,
      render: (v: boolean) => (v ? <Tag color="green">是</Tag> : <Tag>否</Tag>) },
    { title: '状态', dataIndex: 'status', width: 80,
      render: (s: string) => (s === 'active' ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
    { title: '操作', key: 'act', width: 130,
      render: (_, r) => r.status === 'active' ? (
        <Space size={0}>
          <Button size="small" type="link" onClick={() => openEdit(r)}>编辑</Button>
          <Button size="small" type="link" danger onClick={() => disable(r)}>停用</Button>
        </Space>
      ) : null },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="加班规则"
        description="不同加班场景（工作日延时/休息日/法定节假日）各自适用不同规则：起算与取整、计酬方式、倍率与调休换算。选择「转调休」或「加班费+调休」时，加班额度可转入假期类型的调休额度。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
              新增规则
            </Button>
          </Space>
        }
      />
      <Card>
        {loading ? (
          <LoadingSkeleton />
        ) : error ? (
          <ErrorState error={error} onRetry={load} />
        ) : (
          <Table
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={rows}
            pagination={false}
            locale={{ emptyText: '还没有加班规则——点「新增规则」为工作日/休息日/节假日分别定义加班政策' }}
          />
        )}
      </Card>

      <Modal
        title={editing ? `修改规则：${editing.name}` : '新增加班规则'}
        open={modalOpen}
        onOk={() => void submit()}
        onCancel={() => { setModalOpen(false); setEditing(null) }}
        confirmLoading={busy}
        okText="保存"
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Space size={12}>
            <Form.Item name="code" label="编码" rules={[{ required: true, pattern: /^[a-z][a-z0-9_]*$/, message: '小写字母开头' }]}
              extra={editing ? '编码不可修改' : undefined}>
              <Input placeholder="如 workday_ot" disabled={!!editing} style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="name" label="名称" rules={[{ required: true, message: '必填' }]}>
              <Input placeholder="如 工作日延时加班" style={{ width: 170 }} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="rule_type" label="适用场景" rules={[{ required: true }]}>
              <Select style={{ width: 150 }} options={[
                { value: 'workday', label: '工作日延时' },
                { value: 'restday', label: '休息日加班' },
                { value: 'holiday', label: '法定节假日加班' },
              ]} />
            </Form.Item>
            <Form.Item name="pay_mode" label="计酬方式" rules={[{ required: true }]}
              extra="转调休 = 加班时长按比例计入调休额度">
              <Select style={{ width: 150 }} options={[
                { value: 'ot_pay', label: '付加班费' },
                { value: 'compensatory', label: '转调休' },
                { value: 'both', label: '加班费 + 调休' },
              ]} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="min_minutes" label="起算(分钟)" initialValue={30}
              extra="不足起算时长不计加班">
              <InputNumber min={0} max={480} style={{ width: 110 }} />
            </Form.Item>
            <Form.Item name="round_minutes" label="取整粒度(分钟)" initialValue={30}>
              <InputNumber min={1} max={240} style={{ width: 110 }} />
            </Form.Item>
            <Form.Item name="ratio" label="加班费倍率" initialValue={1.5}>
              <InputNumber min={1} max={10} step={0.1} style={{ width: 100 }} />
            </Form.Item>
          </Space>
          <Space size={12}>
            <Form.Item name="compensatory_ratio" label="转调休比例" initialValue={1}
              extra="1 = 加班 1 小时抵 1 小时调休">
              <InputNumber min={0.1} max={10} step={0.1} style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="need_approval" label="需审批" initialValue={true}>
              <Select style={{ width: 90 }} options={[
                { value: true, label: '是' }, { value: false, label: '否' },
              ]} />
            </Form.Item>
            {/* W14 反馈④：月度加班上限（合规） */}
            <Form.Item name="max_minutes_per_month" label="每人每月加班上限" initialValue={0}
              tooltip="0 = 不限。劳动法建议每月不超过 36 小时（=2160 分钟），超限会被提示"
              extra="0 = 不限制">
              <InputNumber min={0} max={10000} step={30} style={{ width: 110 }} addonAfter="分" />
            </Form.Item>
          </Space>
          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
