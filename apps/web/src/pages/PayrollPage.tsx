/**
 * 薪资管理页（HR 端）：方案配置 → 校验 → 发布 → 试算 → 锁定。
 *
 * 易用性设计：
 * - 顶部步骤指示当前进行到哪一步，HR 不用猜"下一步该干嘛"
 * - 试算按钮明确说明幂等（可反复点），降低操作顾虑
 * - 锁定是唯一不可逆操作 → 用危险确认框，说清后果与替代路径（调整单）
 * - 公式校验错误逐条列出"哪一项、什么问题"，而不是一个笼统红条
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import dayjs from 'dayjs'
import {
  Alert, App, Button, Card, DatePicker, Descriptions, Form, Input, InputNumber,
  Modal, Select, Space, Steps, Table, Tag, Typography,
} from 'antd'
import {
  CheckCircleOutlined, PlusOutlined, ReloadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import {
  payrollApi,
  type PayrollTask,
  type SalaryItem,
  type SalaryScheme,
  type ValidateProblem,
} from '../api/payroll'
import {
  ErrorState, LoadingSkeleton, PageHeader,
} from '../components/States'

const { Text } = Typography

const STATUS_TAG: Record<string, { color: string; label: string }> = {
  draft: { color: 'default', label: '草稿' },
  published: { color: 'green', label: '已发布' },
  calculated: { color: 'blue', label: '试算完成' },
  locked: { color: 'purple', label: '已锁定' },
  void: { color: 'red', label: '已作废' },
}

function StatusTag({ status }: { status: string }) {
  const t = STATUS_TAG[status] ?? { color: 'default', label: status }
  return <Tag color={t.color}>{t.label}</Tag>
}

/** 当前应处的流程步骤（用于顶部 Steps 高亮）。 */
function currentStep(scheme: SalaryScheme | null, tasks: PayrollTask[]): number {
  if (!scheme) return 0
  if (scheme.status !== 'published') {
    return 0
  }
  const locked = tasks.some((t) => t.status === 'locked')
  if (locked) return 3
  const calculated = tasks.some((t) => t.status === 'calculated')
  return calculated ? 2 : 1
}

export default function PayrollPage() {
  const [schemes, setSchemes] = useState<SalaryScheme[]>([])
  const [selected, setSelected] = useState<SalaryScheme | null>(null)
  const [items, setItems] = useState<SalaryItem[]>([])
  const [tasks, setTasks] = useState<PayrollTask[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [schemeModal, setSchemeModal] = useState(false)
  const [itemModal, setItemModal] = useState(false)
  const [problems, setProblems] = useState<ValidateProblem[] | null>(null)
  const [period, setPeriod] = useState<string>(() => {
    const d = new Date()
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
  })
  const [schemeForm] = Form.useForm()
  const [itemForm] = Form.useForm()
  const { message: toast, modal } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await payrollApi.listSchemes()
      setSchemes(list)
      const cur = list.find((s) => s.id === selected?.id) ?? list[0] ?? null
      setSelected(cur)
      if (cur) {
        const [its, ts] = await Promise.all([
          payrollApi.listItems(cur.id),
          payrollApi.listTasks(),
        ])
        setItems(its)
        setTasks(ts)
      } else {
        setItems([])
        setTasks(await payrollApi.listTasks())
      }
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id])

  useEffect(() => {
    void load()
  }, [load])

  const step = useMemo(() => currentStep(selected, tasks), [selected, tasks])

  const createScheme = async (values: Record<string, unknown>) => {
    setBusy(true)
    try {
      const d = values.effective_from as unknown as {
        format: (f: string) => string
      }
      await payrollApi.createScheme({
        code: String(values.code),
        name: String(values.name),
        effective_from: d
          ? d.format('YYYY-MM-DD')
          : String(values.effective_from),
        description: values.description ? String(values.description) : undefined,
      })
      toast.success('方案已创建（草稿）。下一步：添加薪资项。')
      setSchemeModal(false)
      schemeForm.resetFields()
      setSelected(null) // 让 load 重新选中新方案
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建失败')
    } finally {
      setBusy(false)
    }
  }

  const createItem = async (values: Record<string, unknown>) => {
    if (!selected) return
    setBusy(true)
    try {
      await payrollApi.createItem(selected.id, {
        code: String(values.code).toUpperCase(),
        name: String(values.name),
        formula: String(values.formula),
        item_type: String(values.item_type),
        calc_order: Number(values.calc_order ?? 0),
      })
      toast.success('薪资项已添加并即时校验通过')
      setItemModal(false)
      itemForm.resetFields()
      await load()
    } catch (e) {
      // 后端对"引用了未创建的项"会给明确指引，直接透出
      toast.error(e instanceof Error ? e.message : '添加失败')
    } finally {
      setBusy(false)
    }
  }

  const doValidate = async () => {
    if (!selected) return
    setBusy(true)
    setProblems(null)
    try {
      const res = await payrollApi.validate(selected.id)
      if (res.valid) {
        toast.success(res.message)
      } else {
        setProblems(res.problems ?? [])
        toast.error(res.message)
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '校验失败')
    } finally {
      setBusy(false)
    }
  }

  const doPublish = async () => {
    if (!selected) return
    setBusy(true)
    try {
      const res = await payrollApi.publish(selected.id)
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '发布失败')
    } finally {
      setBusy(false)
    }
  }

  const doCalculate = async () => {
    if (!selected) return
    setBusy(true)
    try {
      const res = await payrollApi.calculate({
        scheme_id: selected.id,
        period,
      })
      toast.success(res.message)
      await load()
    } catch (e) {
      // 缺考勤/缺档案的报错都写了下一步怎么做，完整透出
      toast.error(e instanceof Error ? e.message : '试算失败')
    } finally {
      setBusy(false)
    }
  }

  const doLock = (taskId: number) => {
    modal.confirm({
      title: `锁定 ${period} 的工资？`,
      content: (
        <Space direction="vertical" size={4}>
          <Text>锁定后金额不可修改，个税台账将正式累加。</Text>
          <Text type="secondary">
            如后续发现错误，用「调整单」追加补发或冲回，历史不会被篡改。
          </Text>
        </Space>
      ),
      okText: '确认锁定',
      okButtonProps: { danger: true },
      onOk: async () => {
        setBusy(true)
        try {
          const res = await payrollApi.lock(taskId)
          toast.success(res.message)
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '锁定失败')
        } finally {
          setBusy(false)
        }
      },
    })
  }

  const itemColumns: ColumnsType<SalaryItem> = [
    { title: '顺序', dataIndex: 'calc_order', width: 60 },
    { title: '编码', dataIndex: 'code', width: 120 },
    { title: '名称', dataIndex: 'name', width: 140 },
    {
      title: '公式', dataIndex: 'formula',
      render: (f: string) => <Text code copyable={{ text: f }}>{f}</Text>,
    },
    {
      title: '类型', dataIndex: 'item_type', width: 90,
      render: (t: string) => (
        <Tag>{t === 'income' ? '收入' : t === 'deduction' ? '扣款' : t === 'tax' ? '计税' : '统计'}</Tag>
      ),
    },
    {
      title: '计税', dataIndex: 'taxable', width: 70,
      render: (t: boolean) => (t ? '是' : '否'),
    },
  ]

  const taskColumns: ColumnsType<PayrollTask> = [
    { title: '期间', dataIndex: 'period', width: 100 },
    {
      title: '状态', dataIndex: 'status', width: 100,
      render: (s: string) => <StatusTag status={s} />,
    },
    { title: '人数', dataIndex: 'employee_count', width: 80 },
    {
      title: '实发合计', dataIndex: 'total_net',
      render: (v: string | null) => (v == null ? '-' : `¥ ${v}`),
    },
    {
      title: '个税合计', dataIndex: 'total_tax',
      render: (v: string | null) => (v == null ? '-' : `¥ ${v}`),
    },
    {
      title: '操作', width: 120,
      render: (_, t) =>
        t.status === 'calculated' ? (
          <Button size="small" danger onClick={() => doLock(t.id)}>
            锁定
          </Button>
        ) : t.status === 'locked' ? (
          <Text type="secondary">已锁定</Text>
        ) : null,
    },
  ]

  if (loading) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="薪资管理" />
        <LoadingSkeleton />
      </div>
    )
  }
  if (error) {
    return (
      <div style={{ padding: 24 }}>
        <PageHeader title="薪资管理" />
        <ErrorState error={error} onRetry={load} />
      </div>
    )
  }

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="薪资管理"
        description="配置薪资方案 → 校验发布 → 按月试算 → 确认锁定。锁定后金额不可改，修正走调整单。"
      />

      <Card style={{ marginBottom: 16 }}>
        <Steps
          size="small"
          current={step}
          items={[
            { title: '配置方案', description: '薪资项与公式' },
            { title: '校验并发布', description: '发布前强制校验' },
            { title: '按月试算', description: '可反复执行' },
            { title: '锁定', description: '金额定稿' },
          ]}
        />
      </Card>

      <Space style={{ marginBottom: 16 }} wrap>
        <Select
          style={{ width: 280 }}
          placeholder="选择薪资方案"
          value={selected?.id}
          onChange={(id) => setSelected(schemes.find((s) => s.id === id) ?? null)}
          options={schemes.map((s) => ({
            value: s.id,
            label: `${s.name}（${s.version}）`,
          }))}
        />
        <Button icon={<PlusOutlined />} onClick={() => setSchemeModal(true)}>
          新建方案
        </Button>
        {selected && (
          <>
            <Button icon={<PlusOutlined />} onClick={() => setItemModal(true)}>
              添加薪资项
            </Button>
            <Button onClick={doValidate} loading={busy}>
              校验公式
            </Button>
            {selected.status !== 'published' && (
              <Button type="primary" onClick={doPublish} loading={busy}>
                发布方案
              </Button>
            )}
          </>
        )}
        <Button icon={<ReloadOutlined />} onClick={load} />
      </Space>

      {problems && problems.length > 0 && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 16 }}
          message={`公式校验未通过（${problems.length} 处）`}
          description={problems.map((p, i) => (
            <div key={i}>
              <Text strong>{p.name}({p.code})</Text>：{p.message}
            </div>
          ))}
          closable
          onClose={() => setProblems(null)}
        />
      )}

      {selected ? (
        <>
          <Card title={`方案：${selected.name}`} style={{ marginBottom: 16 }}>
            <Descriptions size="small" column={3}>
              <Descriptions.Item label="编码">{selected.code}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <StatusTag status={selected.status} />
              </Descriptions.Item>
              <Descriptions.Item label="生效日期">
                {selected.effective_from}
              </Descriptions.Item>
            </Descriptions>
            <Table
              rowKey="id"
              size="small"
              style={{ marginTop: 12 }}
              columns={itemColumns}
              dataSource={items}
              pagination={false}
              locale={{ emptyText: '尚未配置薪资项——点上方「添加薪资项」开始' }}
            />
          </Card>

          <Card
            title="按月算薪"
            extra={
              selected.status === 'published' && (
                <Space>
                  <DatePicker
                    picker="month"
                    defaultValue={dayjs()}
                    onChange={(d) => {
                      if (d) setPeriod(d.format('YYYY-MM'))
                    }}
                    allowClear={false}
                  />
                  <Button type="primary" loading={busy} onClick={doCalculate}>
                    试算 {period}
                  </Button>
                </Space>
              )
            }
          >
            {selected.status !== 'published' ? (
              <Alert
                type="info"
                showIcon
                message="方案尚未发布"
                description="校验通过并发布后才能试算。"
              />
            ) : (
              <>
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message="试算可以反复执行"
                  description="结果不会重复累加，改完考勤或薪资档案后重新试算即可覆盖草稿；确认无误后再锁定。"
                />
                <Table
                  rowKey="id"
                  size="small"
                  columns={taskColumns}
                  dataSource={tasks}
                  pagination={false}
                  locale={{ emptyText: '还没有算薪记录' }}
                />
              </>
            )}
          </Card>
        </>
      ) : (
        <Card>
          <Alert
            type="info"
            showIcon
            icon={<CheckCircleOutlined />}
            message="从新建方案开始"
            description="一个方案 = 一套薪资项与公式（如基本工资、加班费、全勤扣款）。先建方案，再加薪资项。"
          />
        </Card>
      )}

      <Modal
        title="新建薪资方案"
        open={schemeModal}
        onCancel={() => setSchemeModal(false)}
        onOk={() => schemeForm.submit()}
        confirmLoading={busy}
        okText="创建"
      >
        <Form form={schemeForm} layout="vertical" onFinish={createScheme}>
          <Form.Item
            name="code"
            label="方案编码"
            rules={[
              { required: true, message: '请输入编码' },
              { pattern: /^[A-Za-z0-9_-]+$/, message: '仅限字母数字与 - _' },
            ]}
          >
            <Input placeholder="如 MONTHLY-STD" />
          </Form.Item>
          <Form.Item
            name="name"
            label="方案名称"
            rules={[{ required: true, message: '请输入名称' }]}
          >
            <Input placeholder="如 标准月薪方案" />
          </Form.Item>
          <Form.Item
            name="effective_from"
            label="生效日期"
            rules={[{ required: true, message: '请选择生效日期' }]}
          >
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="description" label="描述（可选）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={`添加薪资项 → ${selected?.name ?? ''}`}
        open={itemModal}
        onCancel={() => setItemModal(false)}
        onOk={() => itemForm.submit()}
        confirmLoading={busy}
        okText="添加"
      >
        <Form form={itemForm} layout="vertical" onFinish={createItem}>
          <Space size={12}>
            <Form.Item
              name="code"
              label="编码"
              rules={[
                { required: true, message: '必填' },
                { pattern: /^[A-Za-z][A-Za-z0-9_]*$/, message: '字母开头，仅限字母数字下划线' },
              ]}
            >
              <Input placeholder="BASE" />
            </Form.Item>
            <Form.Item
              name="name"
              label="名称"
              rules={[{ required: true, message: '必填' }]}
            >
              <Input placeholder="基本工资" />
            </Form.Item>
          </Space>
          <Form.Item
            name="formula"
            label="公式（可引用其他薪资项编码或系统字段）"
            extra="可用：base_salary、attendance_factor、daily_rate、hourly_rate、total_ot_pay、late_minutes、absent_days 等"
          >
            <Input.TextArea
              rows={2}
              placeholder="如：base_salary * attendance_factor + total_ot_pay"
            />
          </Form.Item>
          <Space size={12}>
            <Form.Item name="item_type" label="类型" initialValue="income">
              <Select
                style={{ width: 120 }}
                options={[
                  { value: 'income', label: '收入项' },
                  { value: 'deduction', label: '扣款项' },
                  { value: 'statistical', label: '统计（不进合计）' },
                ]}
              />
            </Form.Item>
            <Form.Item
              name="calc_order"
              label="计算顺序"
              initialValue={10}
            >
              <InputNumber min={0} max={9999} style={{ width: 100 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>
    </div>
  )
}
