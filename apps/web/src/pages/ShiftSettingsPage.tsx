/**
 * 班次设置页（W12 用户反馈⑩）：考勤班次独立配置入口。
 *
 * 从考勤工作台中拆出——班次是基础数据，不该藏在个人工作台里。
 * 支持：新增（含弹性/不定时/休班次、多班段）、停用（软删，不破坏历史排班）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Alert, App, Button, Card, Col, Form, Input, InputNumber, Modal,
  Row, Select, Space, Table, Tag, Tooltip, Typography,
} from 'antd'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { schedulingApi, type Shift } from '../api/scheduling'
import { formatDuration, formatMinute } from '../utils/attendance'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

const KIND_LABEL: Record<string, string> = {
  fixed: '固定', flexible: '弹性', free: '不定时', rest: '休',
}

export default function ShiftSettingsPage() {
  const [shifts, setShifts] = useState<Shift[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [form] = Form.useForm()
  const { message: toast, modal } = App.useApp()

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setShifts(await schedulingApi.listShifts())
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const createShift = async (values: Record<string, unknown>) => {
    setBusy(true)
    try {
      const hhmm = (v: unknown, fallback = '00:00') => String(v ?? fallback)
      // 多班段（W11）：收集班段编辑器里非空的行
      const segs: { start: string; end: string; kind: string; punch: string }[] = []
      if (Array.isArray(values.segments)) {
        for (const s of values.segments as Record<string, string>[]) {
          if (s && s.start && s.end) {
            segs.push({
              start: hhmm(s.start), end: hhmm(s.end),
              kind: s.kind ?? 'work',
              punch: s.punch ?? 'required',
            })
          }
        }
      }
      const kind = String(values.shift_kind ?? 'fixed')
      await schedulingApi.createShift({
        code: String(values.code),
        name: String(values.name),
        start_minute: Number(values.start_minute),
        end_minute: Number(values.end_minute),
        break_start_minute:
          values.break_start_minute === undefined ? null : Number(values.break_start_minute),
        break_end_minute:
          values.break_end_minute === undefined ? null : Number(values.break_end_minute),
        late_tolerance_minutes: Number(values.late_tolerance_minutes ?? 0),
        early_tolerance_minutes: Number(values.early_tolerance_minutes ?? 0),
        shift_kind: kind,
        flexible_minutes: kind === 'flexible' ? Number(values.flexible_minutes ?? 0) : 0,
        segments: segs.length > 0 ? segs : null,
      })
      toast.success('班次已创建')
      setModalOpen(false)
      form.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建班次失败')
    } finally {
      setBusy(false)
    }
  }

  const disableShift = (s: Shift) => {
    modal.confirm({
      title: `停用班次「${s.name}」？`,
      content: '停用后不能再排新班，已有排班与历史考勤不受影响（不物理删除）。',
      okText: '停用',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await schedulingApi.deleteShift(s.id)
          toast.success('已停用')
          await load()
        } catch (e) {
          toast.error(e instanceof Error ? e.message : '停用失败')
        }
      },
    })
  }

  const columns: ColumnsType<Shift> = [
    { title: '编码', dataIndex: 'code', width: 110 },
    { title: '名称', dataIndex: 'name', width: 150 },
    {
      title: '类型', dataIndex: 'shift_kind', width: 90,
      render: (k: string | undefined) =>
        k && k !== 'fixed' ? <Tag color="blue">{KIND_LABEL[k] ?? k}</Tag> : <Tag>固定</Tag>,
    },
    {
      title: '时段', width: 180,
      render: (_, r: Shift) => (
        <Space>
          <span>{formatMinute(r.start_minute)}</span>
          <Text type="secondary">→</Text>
          <span>{formatMinute(r.end_minute)}</span>
          {r.crosses_midnight && (
            <Tooltip title="该班次跨日，下班时间属于次日；工时归属开始日">
              <Tag color="purple">跨日</Tag>
            </Tooltip>
          )}
        </Space>
      ),
    },
    {
      title: '休息时段', width: 140,
      render: (_, r: Shift) =>
        r.break_start_minute !== null && r.break_end_minute !== null ? (
          <span>{formatMinute(r.break_start_minute)} – {formatMinute(r.break_end_minute)}</span>
        ) : (
          <Text type="secondary">无</Text>
        ),
    },
    {
      title: '标准工时', dataIndex: 'standard_minutes', width: 100,
      render: (v: number) => <Text strong>{formatDuration(v)}</Text>,
    },
    {
      title: '迟到/早退容忍', key: 'tol', width: 130,
      render: (_, r: Shift) => `${r.late_tolerance_minutes} / ${r.early_tolerance_minutes} 分`,
    },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) =>
        s === 'active' ? <Tag color="green">启用</Tag> : <Tag color="default">已停用</Tag>,
    },
    {
      title: '操作', key: 'act', width: 90,
      render: (_, r: Shift) =>
        r.status === 'active' ? (
          <Button size="small" danger onClick={() => disableShift(r)}>停用</Button>
        ) : null,
    },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="班次设置"
        description="班次是考勤计算的基础：迟到/早退/加班都依据班次时段与容忍参数。修改班次后请在考勤工作台「重新计算」。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setModalOpen(true)}>
              新增班次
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
            dataSource={shifts}
            pagination={false}
            locale={{ emptyText: '尚未配置班次——未配置班次时无法计算迟到、早退与加班' }}
          />
        )}
      </Card>

      <Modal
        title="新增班次"
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={busy}
        okText="创建"
        width={640}
      >
        <Form form={form} layout="vertical" onFinish={createShift}>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item
                name="code"
                label="班次编码"
                rules={[{ required: true, message: '请输入班次编码' }]}
                extra="创建后不可修改"
              >
                <Input placeholder="如 DAY / NIGHT" maxLength={32} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="name"
                label="班次名称"
                rules={[{ required: true, message: '请输入班次名称' }]}
              >
                <Input placeholder="如 常日班" maxLength={64} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="shift_kind" label="班次类型" initialValue="fixed"
                extra="弹性=宽放内到岗不算迟到；不定时=不记迟到早退">
                <Select
                  options={[
                    { value: 'fixed', label: '固定班次' },
                    { value: 'flexible', label: '弹性班次' },
                    { value: 'free', label: '不定时班次' },
                    { value: 'rest', label: '休班次' },
                  ]}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item noStyle shouldUpdate={(p, c) => p.shift_kind !== c.shift_kind}>
            {({ getFieldValue }) =>
              getFieldValue('shift_kind') === 'flexible' ? (
                <Form.Item name="flexible_minutes" label="弹性宽放（分钟）" initialValue={60}
                  extra="上班打卡在班次开始 ±N 分钟内不算迟到，下班同理">
                  <InputNumber min={0} max={480} style={{ width: 200 }} addonAfter="分" />
                </Form.Item>
              ) : null
            }
          </Form.Item>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item
                name="start_minute"
                label="上班时间（自 00:00 起分钟数）"
                rules={[{ required: true, message: '请填写上班时间' }]}
              >
                <InputNumber min={0} max={2880} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item
                name="end_minute"
                label="下班时间"
                rules={[{ required: true, message: '请填写下班时间' }]}
                extra="小于上班时间表示跨日"
              >
                <InputNumber min={0} max={2880} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="break_start_minute" label="休息开始">
                <InputNumber min={0} max={2880} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="break_end_minute" label="休息结束">
                <InputNumber min={0} max={2880} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="late_tolerance_minutes" label="迟到容忍" initialValue={0}>
                <InputNumber min={0} max={240} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="early_tolerance_minutes" label="早退容忍" initialValue={0}>
                <InputNumber min={0} max={240} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
          </Row>
          <Alert
            type="info"
            showIcon
            message="标准工时自动计算。两段式上班（如 8-12 + 13-17）可直接用「上班+休息」表达。"
          />
        </Form>
      </Modal>
    </div>
  )
}
