/**
 * 考勤工作台：班次管理 + 月度考勤总览。
 *
 * 易用性设计（见 docs/design/frontend-page-design.md §4）：
 * - 月历一眼看出哪天有异常，不必逐行翻表格
 * - 月度汇总把加班/旷工/迟到集中在顶部，HR 不用自己加
 * - 「重新计算」明确说明是幂等的（不会重复累加），降低点击顾虑
 * - 跨日班次显示为「次日 07:00」而不是「07:00」，避免误读
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, App, Badge, Button, Card, Col, Empty, Form, Input,
  InputNumber, Modal, Row, Segmented, Select, Space, Statistic, Table, Tag, Tooltip, Typography,
} from 'antd'
import {
  CalendarOutlined, ReloadOutlined, PlusOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { schedulingApi, type DailyAttendance, type Shift } from '../api/scheduling'
import {
  buildMonthGrid, formatDuration, formatMinute, monthRange, parseExceptions, summarize,
} from '../utils/attendance'
import {
  ErrorState, LoadingSkeleton, NoResultEmpty, PageHeader,
} from '../components/States'

const { Text } = Typography
const TODAY = new Date()

export default function AttendanceWorkbenchPage() {
  const [year, setYear] = useState(TODAY.getFullYear())
  const [month, setMonth] = useState(TODAY.getMonth() + 1)
  const [view, setView] = useState<'calendar' | 'table'>('calendar')
  const [shifts, setShifts] = useState<Shift[]>([])
  const [rows, setRows] = useState<DailyAttendance[]>([])
  const [loading, setLoading] = useState(true)
  const [calculating, setCalculating] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [shiftModal, setShiftModal] = useState(false)
  const [form] = Form.useForm()
  const { message: toast, modal } = App.useApp()

  const range = useMemo(() => monthRange(year, month), [year, month])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [shiftList, daily] = await Promise.all([
        schedulingApi.listShifts(),
        schedulingApi.listDaily({
          start_date: range.start,
          end_date: range.end,
          page_size: 200,
        }),
      ])
      setShifts(shiftList)
      setRows(daily.items)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [range])

  useEffect(() => {
    void load()
  }, [load])

  const summary = useMemo(() => summarize(rows), [rows])
  const cells = useMemo(() => buildMonthGrid(year, month, TODAY), [year, month])
  const byDate = useMemo(() => {
    const m = new Map<string, DailyAttendance[]>()
    for (const r of rows) {
      const list = m.get(r.work_date) ?? []
      list.push(r)
      m.set(r.work_date, list)
    }
    return m
  }, [rows])

  const recalc = async () => {
    setCalculating(true)
    try {
      const res = await schedulingApi.recalculate({
        start_date: range.start,
        end_date: range.end,
      })
      toast.success(res.message)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '重算失败，请稍后重试')
    } finally {
      setCalculating(false)
    }
  }

  const doRecalc = () => {
    modal.confirm({
      title: '重新计算本月考勤？',
      content: (
        <Space direction="vertical" size={4}>
          <span>将根据已导入的打卡记录重算 {range.start} 至 {range.end}。</span>
          <Text type="secondary">
            此操作是安全的：重复执行不会把加班天数越加越多，结果始终一致。
          </Text>
        </Space>
      ),
      okText: '开始重算',
      onOk: recalc,
    })
  }

  const createShift = async (values: Record<string, unknown>) => {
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
          values.break_start_minute === undefined
            ? null
            : Number(values.break_start_minute),
        break_end_minute:
          values.break_end_minute === undefined ? null : Number(values.break_end_minute),
        late_tolerance_minutes: Number(values.late_tolerance_minutes ?? 0),
        early_tolerance_minutes: Number(values.early_tolerance_minutes ?? 0),
        shift_kind: kind,
        flexible_minutes: kind === 'flexible' ? Number(values.flexible_minutes ?? 0) : 0,
        segments: segs.length > 0 ? segs : null,
      })
      toast.success('班次已创建')
      setShiftModal(false)
      form.resetFields()
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '创建班次失败')
    }
  }

  const columns: ColumnsType<DailyAttendance> = [
    { title: '日期', dataIndex: 'work_date', width: 120 },
    { title: '标准工时', dataIndex: 'standard_minutes', width: 100, render: formatDuration },
    { title: '实际出勤', dataIndex: 'actual_minutes', width: 100, render: formatDuration },
    {
      title: '工作日加班',
      dataIndex: 'workday_ot_minutes',
      width: 110,
      render: (v: number) => (v > 0 ? <Text strong>{formatDuration(v)}</Text> : '—'),
    },
    {
      title: '休息日加班',
      dataIndex: 'restday_ot_minutes',
      width: 110,
      render: (v: number) => (v > 0 ? <Text strong>{formatDuration(v)}</Text> : '—'),
    },
    {
      title: '法定加班',
      dataIndex: 'holiday_ot_minutes',
      width: 110,
      render: (v: number) => (v > 0 ? <Text strong>{formatDuration(v)}</Text> : '—'),
    },
    {
      title: '异常',
      dataIndex: 'exceptions',
      render: (v: string | null) => {
        const tags = parseExceptions(v)
        return tags.length ? (
          <Space wrap size={4}>
            {tags.map((t) => (
              <Tag key={t.text} color={t.color}>{t.text}</Tag>
            ))}
          </Space>
        ) : (
          <Tag color="green">正常</Tag>
        )
      },
    },
  ]

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <PageHeader
        title="考勤工作台"
        description="考勤数据由外部系统导入。修改排班后重新计算，结果始终一致，可放心重复执行。"
      />

      {error !== null && <ErrorState error={error} onRetry={load} />}
      {loading && <LoadingSkeleton rows={6} />}

      {!loading && !error && (
        <>
          {/* 月度汇总：HR 最关心的数字直接置顶 */}
          <Row gutter={[16, 16]}>
            <Col xs={12} sm={8} lg={4}>
              <Card size="small">
                <Statistic title="统计天数" value={summary.days} suffix="天" />
              </Card>
            </Col>
            <Col xs={12} sm={8} lg={4}>
              <Card size="small">
                <Statistic title="加班合计" value={formatDuration(summary.totalOt)} />
              </Card>
            </Col>
            <Col xs={12} sm={8} lg={4}>
              <Card size="small">
                <Statistic
                  title="工作日加班"
                  value={formatDuration(summary.workdayOt)}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8} lg={4}>
              <Card size="small">
                <Statistic
                  title="旷工"
                  value={summary.absentDays}
                  suffix="天"
                  valueStyle={{ color: summary.absentDays > 0 ? '#cf1322' : undefined }}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8} lg={4}>
              <Card size="small">
                <Statistic
                  title="迟到/早退"
                  value={summary.lateDays}
                  suffix="天"
                  valueStyle={{ color: summary.lateDays > 0 ? '#d46b08' : undefined }}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8} lg={4}>
              <Card size="small">
                <Statistic title="缺卡" value={summary.missingDays} suffix="天" />
              </Card>
            </Col>
          </Row>

          {(summary.absentDays > 0 || summary.missingDays > 0) && (
            <Alert
              type="warning"
              showIcon
              message={`本月有 ${summary.absentDays} 天旷工、${summary.missingDays} 天缺卡`}
              description="缺卡通常是外部系统漏报，请核对导入数据；旷工需确认是否有未提交的请假。"
            />
          )}

          <Card
            size="small"
            title={
              <Space>
                <CalendarOutlined />
                <span>
                  {year} 年 {month} 月
                </span>
              </Space>
            }
            extra={
              <Space wrap>
                <Button.Group>
                  <Button onClick={() => shiftMonth(-1)}>上月</Button>
                  <Button onClick={goToday}>本月</Button>
                  <Button onClick={() => shiftMonth(1)}>下月</Button>
                </Button.Group>
                <Segmented
                  value={view}
                  onChange={(v) => setView(v as 'calendar' | 'table')}
                  options={[
                    { label: '月历', value: 'calendar' },
                    { label: '明细', value: 'table' },
                  ]}
                />
                <Tooltip title="按已导入的打卡重算；重复执行结果一致">
                  <Button
                    icon={<ReloadOutlined />}
                    loading={calculating}
                    onClick={doRecalc}
                  >
                    重新计算
                  </Button>
                </Tooltip>
              </Space>
            }
          >
            {view === 'calendar' ? (
              <CalendarGrid cells={cells} byDate={byDate} />
            ) : rows.length === 0 ? (
              <NoResultEmpty keyword={range.start} />
            ) : (
              <Table
                size="small"
                rowKey="id"
                dataSource={rows}
                columns={columns}
                pagination={{ pageSize: 20, showSizeChanger: false }}
                scroll={{ x: 900 }}
              />
            )}
          </Card>

          {/* 班次管理 */}
          <Card
            size="small"
            title="班次设置"
            extra={
              <Button
                type="primary"
                size="small"
                icon={<PlusOutlined />}
                onClick={() => setShiftModal(true)}
              >
                新增班次
              </Button>
            }
          >
            {shifts.length === 0 ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  <Space direction="vertical" size={2}>
                    <span>尚未配置班次</span>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      未配置班次时无法计算迟到、早退与加班
                    </Text>
                  </Space>
                }
              >
                <Button type="primary" onClick={() => setShiftModal(true)}>
                  添加第一个班次
                </Button>
              </Empty>
            ) : (
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={shifts}
                columns={[
                  { title: '编码', dataIndex: 'code', width: 120 },
                  { title: '名称', dataIndex: 'name', width: 140 },
                  {
                    title: '时段',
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
                    title: '休息时段',
                    render: (_, r: Shift) =>
                      r.break_start_minute !== null && r.break_end_minute !== null ? (
                        <span>
                          {formatMinute(r.break_start_minute)} –{' '}
                          {formatMinute(r.break_end_minute)}
                        </span>
                      ) : (
                        <Text type="secondary">无</Text>
                      ),
                  },
                  {
                    title: '标准工时',
                    dataIndex: 'standard_minutes',
                    render: (v: number) => <Text strong>{formatDuration(v)}</Text>,
                  },
                  {
                    title: '迟到容忍',
                    dataIndex: 'late_tolerance_minutes',
                    render: (v: number) => `${v} 分钟`,
                  },
                ]}
              />
            )}
          </Card>
        </>
      )}

      <Modal
        title="新增班次"
        open={shiftModal}
        onCancel={() => setShiftModal(false)}
        onOk={() => form.submit()}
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
              <Form.Item
                name="early_tolerance_minutes"
                label="早退容忍"
                initialValue={0}
              >
                <InputNumber min={0} max={240} style={{ width: '100%' }} addonAfter="分" />
              </Form.Item>
            </Col>
          </Row>
          <Alert
            type="info"
            showIcon
            message="标准工时自动计算。两段式上班（如 8-12 + 13-17）可直接用「上班+休息」表达；更复杂的多班段后续可在排班页扩展。"
          />
        </Form>
      </Modal>
    </Space>
  )

  function shiftMonth(delta: number) {
    let m = month + delta
    let y = year
    if (m < 1) {
      m = 12
      y -= 1
    } else if (m > 12) {
      m = 1
      y += 1
    }
    setYear(y)
    setMonth(m)
  }

  function goToday() {
    setYear(TODAY.getFullYear())
    setMonth(TODAY.getMonth() + 1)
  }
}

/** 月历网格：异常日期高亮，一眼看出问题。 */
function CalendarGrid({
  cells,
  byDate,
}: {
  cells: ReturnType<typeof buildMonthGrid>
  byDate: Map<string, DailyAttendance[]>
}) {
  const weekdays = ['一', '二', '三', '四', '五', '六', '日']
  return (
    <div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(7, 1fr)',
          gap: 4,
          marginBottom: 8,
        }}
      >
        {weekdays.map((w, i) => (
          <div
            key={w}
            style={{
              textAlign: 'center',
              fontWeight: i >= 5 ? 600 : 400,
              color: i >= 5 ? '#d46b08' : undefined,
            }}
          >
            {w}
          </div>
        ))}
      </div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(7, 1fr)',
          gap: 4,
        }}
      >
        {cells.map((c) => {
          const dayRows = byDate.get(c.date) ?? []
          const hasException = dayRows.some(
            (r) => r.is_absent || r.is_missing_punch || r.exceptions,
          )
          const ot = dayRows.reduce(
            (a, r) => a + r.workday_ot_minutes + r.restday_ot_minutes + r.holiday_ot_minutes,
            0,
          )
          return (
            <div
              key={c.date}
              style={{
                minHeight: 62,
                padding: 4,
                borderRadius: 4,
                border: c.isToday ? '1px solid #1677ff' : '1px solid #f0f0f0',
                background: c.inMonth ? undefined : '#fafafa',
                opacity: c.inMonth ? 1 : 0.5,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span style={{ fontSize: 12, color: c.isWeekend ? '#d46b08' : '#8c8c8c' }}>
                  {c.day}
                </span>
                {hasException && (
                  <Badge status="error" title="存在异常" />
                )}
              </div>
              {dayRows.length > 0 && (
                <div style={{ fontSize: 11, marginTop: 2 }}>
                  <div style={{ color: '#8c8c8c' }}>{dayRows.length} 人</div>
                  {ot > 0 && (
                    <div style={{ color: '#1677ff' }}>加班 {formatDuration(ot)}</div>
                  )}
                  {parseExceptions(dayRows[0].exceptions)
                    .slice(0, 1)
                    .map((t) => (
                      <Tag key={t.text} color={t.color} style={{ fontSize: 10, lineHeight: '16px', marginInlineEnd: 0 }}>
                        {t.text}
                      </Tag>
                    ))}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
