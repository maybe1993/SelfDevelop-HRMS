import { AttendanceAccessProvider, AttendanceWriteButton, useAttendanceAccess, useAttendanceConfirm } from '../components/AttendanceAccess'
import type { CurrentUser } from '../api/client'
/**
 * 考勤工作台：班次管理 + 月度考勤总览。
 *
 * 易用性设计（见 docs/design/frontend-page-design.md §4）：
 * - 月历一眼看出哪天有异常，不必逐行翻表格
 * - 月度汇总把加班/旷工/迟到集中在顶部，HR 不用自己加
 * - 「重新计算」明确说明是幂等的（不会重复累加），降低点击顾虑
 * - 跨日班次显示为「次日 07:00」而不是「07:00」，避免误读
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, App, Badge, Button, Card, Col,
  Row, Segmented, Space, Statistic, Table, Tag, Tooltip, Typography,
} from 'antd'
import {
  CalendarOutlined, ReloadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { schedulingApi, type DailyAttendance, type Shift } from '../api/scheduling'
import { loadAttendanceMonth } from '../api/attendanceMonth'
import {
  actualPunctualityText, attendanceDisplay, buildMonthGrid, dailyExceptionTags, formatDuration, formatMinute, monthRange, summarize,
} from '../utils/attendance'
import {
  LoadingSkeleton, NoResultEmpty, PageHeader,
} from '../components/States'

const { Text } = Typography
const TODAY = new Date()

export default function AttendanceWorkbenchPage({ user }: { user?: CurrentUser | null }) {
  return <AttendanceAccessProvider user={user}><AttendanceWorkbenchPageContent /></AttendanceAccessProvider>
}

function AttendanceWorkbenchPageContent() {
  const access = useAttendanceAccess()
  const active = useRef(true)
  useEffect(() => { active.current = true; return () => { active.current = false } }, [])
  const [year, setYear] = useState(TODAY.getFullYear())
  const [month, setMonth] = useState(TODAY.getMonth() + 1)
  const [view, setView] = useState<'calendar' | 'table'>('calendar')
  const [shifts, setShifts] = useState<Shift[]>([])
  const [rows, setRows] = useState<DailyAttendance[]>([])
  const [loading, setLoading] = useState(true)
  const [calculating, setCalculating] = useState(false)
  const [skipped, setSkipped] = useState<NonNullable<Awaited<ReturnType<typeof schedulingApi.recalculate>>['skipped_locked_employees']>>([])
  const [pendingCount, setPendingCount] = useState(0)
  const [error, setError] = useState<unknown>(null)
  const { message: toast } = App.useApp()
  const modal = useAttendanceConfirm()

  const range = useMemo(() => monthRange(year, month), [year, month])
  const rangeKey = `${range.start}:${range.end}`
  const currentRange = useRef(rangeKey)
  currentRange.current = rangeKey
  useEffect(() => { setSkipped([]) }, [rangeKey])
  const loadSequence = useRef(0)
  const [loadedRange, setLoadedRange] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (currentRange.current !== rangeKey) return
    const sequence = ++loadSequence.current
    setLoading(true)
    setError(null)
    setRows([])
    setShifts([])
    setPendingCount(0)
    setLoadedRange(null)
    const isCurrent = () => sequence === loadSequence.current && currentRange.current === rangeKey
    try {
      const [shiftList, daily, freshness] = await Promise.all([
        schedulingApi.listShifts(),
        loadAttendanceMonth(range.start, range.end),
        schedulingApi.recalculationStatus(range.start, range.end),
      ])
      if (!isCurrent()) return
      setPendingCount(freshness.pending_count)
      setShifts(shiftList)
      setRows(daily.map(attendanceDisplay))
      setLoadedRange(rangeKey)
    } catch (e) {
      if (isCurrent()) setError(e)
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }, [range, rangeKey])

  useEffect(() => {
    void load()
    return () => { loadSequence.current++ }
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
    if (!active.current || !access.can('recalculate')) return
    setCalculating(true)
    setSkipped([])
    const isCurrent = () => active.current && currentRange.current === rangeKey && access.can('recalculate')
    try {
      const res = await schedulingApi.recalculate({
        start_date: range.start,
        end_date: range.end,
      })
      if (!isCurrent()) return
      setSkipped(res.skipped_locked_employees ?? [])
      toast.success(res.message)
      await load()
    } catch (e) {
      if (isCurrent()) toast.error(e instanceof Error ? e.message : '重算失败，请稍后重试')
    } finally {
      if (active.current) setCalculating(false)
    }
  }

  const doRecalc = () => {
    modal.confirm({
      title: '重新计算本月考勤？',
      content: (
        <Space direction="vertical" size={4}>
          <span>将根据已导入的打卡记录重算 {range.start} 至 {range.end}。</span>
          <Text type="secondary">
            所选期间内有锁定记录的员工将整人跳过，保留该员工本次全部日期的考勤结果。其余员工都要有有效排班，休息日安排休息班；缺少排班时，本次其余员工也不保存。重复重算不会累加。
          </Text>
        </Space>
      ),
      okText: '开始重算',
      onOk: recalc,
    }, 'recalculate')
  }

  const columns: ColumnsType<DailyAttendance> = [
    { title: '日期', dataIndex: 'work_date', width: 120 },
    { title: '标准工时', dataIndex: 'standard_minutes', width: 100, render: formatDuration },
    { title: '原打卡工时', key: 'raw', width: 100, render: (_, r) => r.raw_attendance ? formatDuration(r.raw_attendance.actual_minutes) : '—' },
    { title: '考勤出勤', dataIndex: 'actual_minutes', width: 100, render: formatDuration },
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
    { title: '实际迟到／早退', key: 'punctuality', width: 145, render: (_, row) => actualPunctualityText(row) },
    {
      title: '异常',
      key: 'exceptions',
      render: (_, row) => {
        if (row.needs_recalculation) return <Tag color="red">需重算考勤</Tag>
        const tags = dailyExceptionTags(row)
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
        description="考勤数据由外部系统导入。排班、班次、节假日、打卡或请假变化后先重算，再刷新月报或试算工资；工作日和休息日都要先排班。"
      />

      {skipped.length > 0 && <Alert type="info" showIcon message={`已跳过 ${skipped.length} 位已锁定员工，原考勤结果保留`}
        description={<>
          <p>这些员工在所选期间内有锁定记录，本次全部日期均未重算，包括管理员已调整的结果。需要重算时，请先由 HR 填写原因解锁。</p>
          <Table size="small" rowKey="employee_id" dataSource={skipped} pagination={{ pageSize: 10, showSizeChanger: true }} columns={[
            { title: '工号', dataIndex: 'employee_no' },
            { title: '姓名', dataIndex: 'employee_name' },
            { title: '锁定日期', render: (_, row) => row.locked_periods.map(p => `${p.start_date} 至 ${p.end_date}`).join('；') },
            { title: '跳过原因', render: () => '已锁定，保留原考勤结果' },
          ]} />
        </>} />}

      <Card size="small"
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
                <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
                <Tooltip title="按已导入的打卡重算；重复执行结果一致">
                  <AttendanceWriteButton operation="recalculate"
                    icon={<ReloadOutlined />}
                    loading={calculating}
                    disabled={loading || error !== null || loadedRange !== rangeKey}
                    onClick={doRecalc}
                  >
                    重新计算
                  </AttendanceWriteButton>
                </Tooltip>
              </Space>
            }
      />
      {error !== null && <Alert type="error" showIcon message="本月考勤资料未完整读取"
        description="请重新读取本月资料，完整读取后再查看统计和月历。"
        action={<Button onClick={load}>重试</Button>} />}
      {(loading || (!error && loadedRange !== rangeKey)) && <LoadingSkeleton rows={6} />}

      {!loading && !error && loadedRange === rangeKey && (
        <>
          {pendingCount > 0 && <Alert type="warning" showIcon
            message={`本月有${pendingCount}条考勤记录需要更新，以下统计仍为更新前结果。`}
            description={access.can('recalculate') ? '请到考勤日报查看具体员工和日期，补齐排班后重新计算；更新前不能用于工资试算。' : '请联系考勤管理员核对并更新这些日期；更新前不能用于工资试算。'} />}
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
                  title="迟到／早退异常"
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
                scroll={{ x: 1050 }}
              />
            )}
          </Card>

          {/* W12 用户反馈⑩：班次设置已拆分为独立页面（/attendance/shifts） */}
          <Card
            size="small"
            title="班次设置"
            extra={
              <Button size="small" onClick={() => (window.location.href = '/attendance/shifts')}>
                前往班次设置
              </Button>
            }
          >
            {shifts.length === 0 ? (
              <Text type="secondary">尚未配置班次——未配置班次时无法计算迟到、早退与加班。</Text>
            ) : (
              <Space wrap size={[8, 8]}>
                {shifts.filter((s) => s.status === 'active').map((s) => (
                  <Tag key={s.id} color={s.shift_kind === 'rest' ? 'default' : 'blue'}>
                    {s.name} {formatMinute(s.start_minute)}-{formatMinute(s.end_minute)}
                  </Tag>
                ))}
              </Space>
            )}
          </Card>
        </>
      )}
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
            (r) => r.is_absent || r.is_missing_punch || dailyExceptionTags(r).length > 0,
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
                  {dailyExceptionTags(dayRows[0])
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
