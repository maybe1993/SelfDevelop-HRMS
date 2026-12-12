import { AttendanceAccessProvider, AttendanceWriteButton, useAttendanceConfirm } from '../components/AttendanceAccess'
import { canAccess } from '../utils/role-access'
import { ApiError, onUnauthorized, type CurrentUser } from '../api/client'
import { useCurrentPage } from '../utils/use-current-page'
import { overtimeCompensationText } from '../utils/overtime-compensation'
import { PublicOutingSourceModal } from '../components/PublicOutingSourceModal'
/**
 * 考勤日报（W12 用户反馈⑫⑬，原「考勤记录总表」升级）。
 *
 * - Tab 分类型查看：日报（每天每人统计）/ 请假 / 加班 / 出差 / 外出
 * - 日报每一行可点开详情抽屉：当天打卡明细、请假明细、加班/出差/外出专项
 * - 打卡 Tab 说明：打卡明细在日报行详情中查看（与日报一一对应）
 */
import { OvertimeSourceModal } from '../components/OvertimeSourceModal'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, Button, DatePicker, Descriptions, Drawer, Input, Segmented, Space, Table, Tag, Typography,
} from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs, { type Dayjs } from 'dayjs'
import {
  schedulingApi,
  type RecordDetail,
  type RecordRow,
  type SpecialRecordRow,
} from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'
import { VirtualizedTable } from '../components/VirtualizedTable'
import { leaveLabel } from '../utils/leave-label'
import { actualPunctualityText, attendanceDisplay, attendanceExceptionText, formatDuration, punchTimeText, punctualityAbnormalities } from '../utils/attendance'

function selectionClock(minute: number) {
  return `${minute >= 1440 ? '次日 ' : ''}${String(Math.floor((minute % 1440) / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
}

function overtimeSourceText(minutes: number, intervals?: [number, number][]) {
  const spans = intervals?.map(([start, end]) => `${selectionClock(start)} 至 ${selectionClock(end)}`).join('、')
  return spans ? `${minutes} 分钟（${spans}）` : `${minutes} 分钟`
}

function normalTimeText(basis: NonNullable<RecordDetail['record']['normal_time_basis']>) {
  if ('policy' in basis) {
    const hours = (minutes: number) => minutes === 0 ? '0 分钟' : formatDuration(minutes)
    const source = basis.attendance_source === 'schedule' ? '本班无需打卡，按排班上下班时间计出勤。' : ''
    return `${source}本班按 ${basis.local_timezone} 当地时间排班。排班应出勤 ${hours(basis.standard_minutes)}，按实际经过时间计入出勤 ${hours(basis.actual_minutes)}。`
  }
  const spans = basis.intervals.map(([start, end]) => `${selectionClock(start)} 至 ${selectionClock(end)}`).join('、')
  if (basis.mode === 'schedule') return `班次无需打卡，按排班工作时段计算。${spans}`
  const coverage = spans ? `已配对的打卡时段为${spans}，其中的固定休息时间已扣除。` : '当天没有成对的上下班打卡。'
  return coverage + (basis.unpaired ? '还有打卡未配对，需要补卡。' : '')
}

function formatPunchSelection(card: import('../api/scheduling').PunchSelection) {
  const source = punchSourceLabel(card.source)
  return `${card.side === 'punch_in' ? '上班' : '下班'}应打 ${selectionClock(card.expected_minute)}，采用 ${selectionClock(card.selected_minute)}（${source}）`
}

function punchSourceLabel(source: string) {
  return ({ csv: '表格导入', manual: '手工记录', makeup_approval: '审批补卡', device: '设备同步' } as Record<string, string>)[source] ?? (/[\u4e00-\u9fff]/.test(source) ? source : '外部系统')
}

const { Text } = Typography

const { RangePicker } = DatePicker

type TabKey = 'daily' | 'leave' | 'overtime' | 'business_trip' | 'outing'

const LEAVE_STATUS: Record<string, { text: string; color: string }> = {
  pending: { text: '待审批', color: 'orange' },
  approved: { text: '已批准', color: 'green' },
  rejected: { text: '已驳回', color: 'red' },
  cancelled: { text: '已撤销', color: 'default' },
}

function fmtMin(m: number | null | undefined): string {
  if (m == null || m === 0) return '-'
  return formatDuration(m)
}

function publicAttendanceNote(record: RecordDetail['record']): string {
  if (record.needs_recalculation) return '当天考勤需要重算，公出是否计入出勤请在重算后核对。'
  const basis = record.public_basis
  const result = record.attendance_result
  const coverage = basis?.day?.coverage
  if (record.needs_recalculation !== false) return '公出出勤状态待核对，请联系HR核对当天方案和计算结果。'
  if (basis == null && result?.processing_kind !== 'public' && result?.processing_kind !== 'closing') {
    return '本页没有公出出勤处理依据；单列分钟只供统计，是否计入出勤请核对当天方案。'
  }
  if (!basis || typeof basis.execution_name !== 'string' || !basis.execution_name.trim()
    || !Number.isSafeInteger(basis.execution_version_id) || basis.execution_version_id <= 0
    || !coverage || !Number.isSafeInteger(coverage.public_minutes) || coverage.public_minutes < 0
    || !Number.isSafeInteger(coverage.punch_public_overlap_minutes) || coverage.punch_public_overlap_minutes < 0
    || coverage.punch_public_overlap_minutes > coverage.public_minutes
    || (result?.processing_kind !== 'public' && result?.processing_kind !== 'closing')) {
    return '公出出勤依据不完整，暂不能确认是否计入出勤。请联系HR核对方案和来源。'
  }
  const applied = result?.processing_kind === 'closing' ? '锁定时已按公出有效覆盖核定出勤' : '已按公出有效覆盖计入当天出勤'
  return `${basis.execution_name}（方案编号${basis.execution_version_id}），${applied}；公出有效覆盖${coverage.public_minutes}分钟，与打卡重复${coverage.punch_public_overlap_minutes}分钟，重复部分只计一次。当天是否全勤、是否仍缺卡，请看本页考勤结果。`
}

function publicStatisticNote(minutes: number | null | undefined, needsRecalculation?: boolean): string {
  if (minutes == null) return '暂无单列统计（不表示无公出）；出勤请看公出出勤依据。'
  const value = needsRecalculation ? `待重算（原统计${minutes}分钟）` : `${minutes}分钟（单列统计）`
  return `${value}；单列分钟不能直接作为出勤分钟，出勤请看公出出勤依据。`
}

const TAB_LABEL: Record<TabKey, string> = {
  daily: '日报', leave: '请假', overtime: '加班',
  business_trip: '出差', outing: '外出',
}

export default function AttendanceRecordsPage({ user }: { user?: CurrentUser | null }) {
  if (!canAccess(user, 'attendance:read')) {
    return <Alert type="info" showIcon message="当前账号没有查看考勤的权限。如需查看日报，请联系系统管理员。" />
  }
  return <AttendanceAccessProvider user={user}><AttendanceRecordsContent
    canReadLeave={canAccess(user, 'leave:read')} canCalculate={canAccess(user, 'attendance:calculate')} /></AttendanceAccessProvider>
}

function AttendanceRecordsContent({ canReadLeave, canCalculate }: { canReadLeave: boolean; canCalculate: boolean }) {
  const { message } = App.useApp()
  const isCurrentPage = useCurrentPage()
  const sessionExpired = useRef(false)
  const modal = useAttendanceConfirm()
  const [pending, setPending] = useState<{ pending_count: number; items: { employee_name: string; work_date: string; message: string }[] }>({ pending_count: 0, items: [] })
  const [tab, setTab] = useState<TabKey>('daily')
  const [rows, setRows] = useState<RecordRow[]>([])
  const [specials, setSpecials] = useState<SpecialRecordRow[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const requestSequence = useRef(0)
  const detailSequence = useRef(0)
  const previousQuery = useRef('')
  const [loadedKey, setLoadedKey] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [keyword, setKeyword] = useState('')
  const [searchText, setSearchText] = useState('')
  const [range, setRange] = useState<[Dayjs, Dayjs]>([
    dayjs().startOf('month'), dayjs().endOf('month'),
  ])
  const [publicSourceId, setPublicSourceId] = useState<number | null>(null)
  const [sourceId, setSourceId] = useState<number | null>(null)
  const [detail, setDetail] = useState<RecordDetail | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)

  const closeDetails = useCallback(() => {
    detailSequence.current++
    setDetailOpen(false)
    setDetail(null)
    setPublicSourceId(null)
    setSourceId(null)
  }, [])

  const expireSession = useCallback(() => {
    if (!isCurrentPage() || sessionExpired.current) return
    sessionExpired.current = true
    requestSequence.current++
    closeDetails()
    setRows([])
    setSpecials([])
    setPending({ pending_count: 0, items: [] })
    setTotal(0)
    setLoadedKey(null)
    setLoading(false)
    setError(new ApiError(401, { code: 'UNAUTHENTICATED', message: '登录状态已失效，请重新登录' }))
  }, [closeDetails, isCurrentPage])

  useEffect(() => onUnauthorized(expireSession), [expireSession])

  const queryKey = `${tab}:${range[0].format('YYYY-MM-DD')}:${range[1].format('YYYY-MM-DD')}:${keyword}:${page}`
  const currentQuery = useRef(queryKey)
  currentQuery.current = queryKey
  const load = useCallback(async () => {
    if (!isCurrentPage() || sessionExpired.current || currentQuery.current !== queryKey) return
    const sequence = ++requestSequence.current
    const isCurrent = () => isCurrentPage() && !sessionExpired.current
      && sequence === requestSequence.current && currentQuery.current === queryKey
    setLoading(true)
    setError(null)
    setRows([])
    setSpecials([])
    setTotal(0)
    setPending({ pending_count: 0, items: [] })
    setLoadedKey(null)
    if (previousQuery.current !== queryKey) {
      previousQuery.current = queryKey
      closeDetails()
    }
    try {
      const start = range[0].format('YYYY-MM-DD')
      const end = range[1].format('YYYY-MM-DD')
      const size = tab === 'daily' ? 200 : 100
      const qs = new URLSearchParams({ start_date: start, end_date: end, page: String(page), page_size: String(size) })
      if (tab !== 'leave' && keyword) qs.set('keyword', keyword)
      if (tab !== 'daily' && tab !== 'leave') qs.set('special_type', tab)
      const [res, freshness] = await Promise.all([
        tab === 'daily' ? schedulingApi.records(qs.toString()) : tab === 'leave' ? schedulingApi.leaves(qs.toString()) : schedulingApi.specialRecords(qs.toString()),
        tab === 'daily' ? schedulingApi.recalculationStatus(start, end) : Promise.resolve(null),
      ])
      if (!isCurrent()) return
      if (!Number.isSafeInteger(res.total) || res.total < 0) throw new Error('记录数量无法核对，请刷新后重试')
      const lastPage = Math.max(1, Math.ceil(res.total / size))
      if (page > lastPage) { setPage(lastPage); return }
      if (res.items.length !== Math.min(size, res.total - (page - 1) * size)
        || new Set(res.items.map(r => r.id)).size !== res.items.length) {
        throw new Error('本页记录不完整或已变化，请刷新后重试')
      }
      // 重新查询可能在调动后成功返回更小的范围。旧详情和先前发出的详情查询一并失效。
      closeDetails()
      if (tab === 'daily') setRows((res.items as RecordRow[]).map(attendanceDisplay))
      else setSpecials(res.items as unknown as SpecialRecordRow[])
      setTotal(res.total)
      if (freshness) setPending(freshness)
      setLoadedKey(queryKey)
      return res.items
    } catch (e) {
      if (!isCurrent()) return
      if (e instanceof ApiError && e.status === 401) expireSession()
      else {
        if (e instanceof ApiError && (e.status === 403 || e.status === 404)) closeDetails()
        setError(e)
      }
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }, [range, keyword, tab, page, queryKey, closeDetails, expireSession, isCurrentPage])

  useEffect(() => {
    void load()
    return () => { requestSequence.current++ }
  }, [load])

  const openDetail = async (id: number) => {
    if (!isCurrentPage() || sessionExpired.current) return
    const key = currentQuery.current
    const sequence = ++detailSequence.current
    const isCurrent = () => isCurrentPage() && !sessionExpired.current
      && currentQuery.current === key && sequence === detailSequence.current
    try {
      const d = await schedulingApi.recordDetail(id)
      if (!isCurrent()) return
      setDetail({ ...d, record: attendanceDisplay(d.record) })
      setDetailOpen(true)
    } catch (e) {
      if (!isCurrent()) return
      if (e instanceof ApiError && e.status === 401) expireSession()
      else {
        closeDetails()
        setError(e)
      }
    }
  }

  const revokeMakeup = (recordId: number, punch: RecordDetail['punches'][number]) => {
    let reason = ''
    modal.confirm({
      title: punch.paired_makeup ? '撤销同一申请的两张补卡？' : '撤销这张审批补卡？',
      content: <Space direction="vertical">
        <Text>{punch.punch_type}卡 {punch.time}。撤销后请重算该班次考勤。</Text>
        <Input.TextArea aria-label="撤销原因" placeholder="请填写撤销原因" maxLength={300}
          onChange={e => { reason = e.target.value }} />
      </Space>,
      okText: '确认撤销',
      cancelText: '返回',
      onOk: async () => {
        if (!reason.trim()) {
          message.error('请填写撤销原因')
          throw new Error('请填写撤销原因')
        }
        try {
          const result = await schedulingApi.revokeMakeup(punch.id, reason.trim())
          if (!isCurrentPage() || sessionExpired.current) return
          message.success(result.message)
          const refreshed = await load()
          if (refreshed?.some(row => row.id === recordId)) await openDetail(recordId)
        } catch (error) {
          if (!isCurrentPage() || sessionExpired.current) return
          if (error instanceof ApiError && error.status === 401) expireSession()
          else message.error(error instanceof Error ? error.message : '撤销失败，请核对')
          throw error
        }
      },
    })
  }

  const excTag = (r: RecordRow) => {
    if (r.needs_recalculation) return <Tag color="red">需重算考勤</Tag>
    const tags = []
    if (r.is_absent) tags.push(<Tag key="a" color="red">旷工</Tag>)
    if (r.is_missing_punch) tags.push(<Tag key="m" color="orange">缺卡</Tag>)
    const { late, early } = punctualityAbnormalities(r)
    if (late) tags.push(<Tag key="l" color="orange">迟到{r.actual_late_minutes === undefined ? fmtMin(r.late_minutes) : ''}</Tag>)
    if (early) tags.push(<Tag key="e" color="orange">早退{r.actual_early_leave_minutes === undefined ? fmtMin(r.early_leave_minutes) : ''}</Tag>)
    if (r.leave_minutes > 0) tags.push(<Tag key="lv" color="cyan">请假{fmtMin(r.leave_minutes)}</Tag>)
    if (tags.length === 0) return <Tag color="green">正常</Tag>
    return <Space size={2} wrap>{tags}</Space>
  }

  const dailyColumns: ColumnsType<RecordRow> = [
    { title: '日期', dataIndex: 'work_date', width: 100 },
    { title: '员工', key: 'emp', width: 130,
      render: (_, r) => (
        <Space size={4}>
          <Text strong>{r.employee_name}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.employee_no}</Text>
        </Space>
      ) },
    { title: '部门', dataIndex: 'department_name', width: 110,
      render: (v: string | null) => v ?? '-' },
    { title: '标准工时', dataIndex: 'standard_minutes', width: 90, align: 'right',
      render: (v: number) => fmtMin(v) },
    { title: '原打卡工时', key: 'raw', width: 90, render: (_, r) => r.raw_attendance ? fmtMin(r.raw_attendance.actual_minutes) : '—' },
    { title: '考勤出勤', dataIndex: 'actual_minutes', width: 90, align: 'right',
      render: (v: number) => fmtMin(v) },
    { title: '外出（单列分钟）', dataIndex: 'outing_minutes', width: 130, render: (v: number | null | undefined, r) => r.needs_recalculation ? '待重算' : v == null ? '暂无单列统计' : `${v}分钟` },
    { title: '出差（单列分钟）', dataIndex: 'trip_minutes', width: 130, render: (v: number | null | undefined, r) => r.needs_recalculation ? '待重算' : v == null ? '暂无单列统计' : `${v}分钟` },
    { title: '加班', key: 'ot', width: 100, align: 'right',
      render: (_, r) => {
        const ot = r.workday_ot_minutes + r.restday_ot_minutes + r.holiday_ot_minutes
        return ot > 0 ? <Text type="warning">{fmtMin(ot)}</Text> : '-'
      } },
    { title: '实际迟到／早退', key: 'punctuality', width: 145, render: (_, r) => actualPunctualityText(r) },
    { title: '状态', key: 'status', width: 220, render: (_, r) => excTag(r) },
    {
      title: '操作', key: 'act', width: 80,
      render: (_, r) => (
        <Button type="link" size="small" onClick={() => void openDetail(r.id)}>详情</Button>
      ),
    },
  ]

  const specialColumns: ColumnsType<SpecialRecordRow> = [
    { title: '审批来源', key: 'approval_source', width: 100, render: (_, r) => r.special_type === 'overtime' ? <Button type="link" onClick={() => setSourceId(r.id)}>查看来源</Button> : ['outing', 'business_trip'].includes(r.special_type) ? <Button type="link" onClick={() => setPublicSourceId(r.id)}>查看来源</Button> : '-' },
    { title: '开始', dataIndex: 'start_date', width: 100 },
    { title: '结束', dataIndex: 'end_date', width: 100 },
    { title: '员工', key: 'emp', width: 140,
      render: (_, r) => (
        <Space size={4}>
          <Text strong>{r.employee_name}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.employee_no}</Text>
        </Space>
      ) },
    { title: '时段', key: 'time', width: 110,
      render: (_, r) => (r.special_type === 'business_trip' && r.hours == null ? '查看来源核对申报时段，单列分钟以日报核对为准' : r.hours != null ? `${r.hours} 小时` : `${r.start_time} - ${r.end_time}`) },
    { title: '目的地', dataIndex: 'destination', width: 120,
      render: (v: string | null) => v ?? '-' },
    { title: '事由', dataIndex: 'reason', ellipsis: true,
      render: (v: string | null) => v ?? '-' },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) => {
        const st = LEAVE_STATUS[s] ?? { text: s, color: 'default' }
        return <Tag color={st.color}>{st.text}</Tag>
      },
    },
  ]

  /* 请假 Tab 列（/attendance/leaves 返回 leave_type_label / leave_days） */
  const leaveColumns: ColumnsType<SpecialRecordRow> = [
    { title: '开始', dataIndex: 'start_date', width: 100 },
    { title: '结束', dataIndex: 'end_date', width: 100 },
    { title: '员工', key: 'emp', width: 130,
      render: (_, r) => <Text strong>{r.employee_name}</Text> },
    { title: '假别', key: 'type', width: 90,
      render: (_, r) => (r as unknown as { leave_type_label?: string }).leave_type_label ?? '-' },
    { title: '天数', key: 'days', width: 80,
      render: (_, r) => `${(r as unknown as { leave_days?: number }).leave_days ?? '-'}` },
    { title: '事由', dataIndex: 'reason', ellipsis: true,
      render: (v: string | null) => v ?? '-' },
    {
      title: '状态', dataIndex: 'status', width: 90,
      render: (s: string) => {
        const st = LEAVE_STATUS[s] ?? { text: s, color: 'default' }
        return <Tag color={st.color}>{st.text}</Tag>
      },
    },
  ]

  if (error instanceof ApiError && error.status === 401) return <ErrorState error={error} />
  return (
    <div style={{ padding: 24 }}>
      {publicSourceId != null && <PublicOutingSourceModal recordId={publicSourceId} onClose={() => setPublicSourceId(null)} onChanged={() => void load()} />}
      {sourceId != null && <OvertimeSourceModal id={sourceId} onClose={() => setSourceId(null)} onChanged={() => void load()} />}
      <PageHeader
        title="考勤日报"
        description="日报为每人每天的考勤统计；点「详情」查看当天打卡/请假/加班/出差明细。加班/出差/外出等专项记录按类型分开查看。"
      />
      {['outing', 'business_trip'].includes(tab) && <Alert style={{ marginBottom: 16 }} showIcon type="info" message="外出、出差保留原申请和批准记录。是否计入出勤、是否仍缺卡，请查看当天日报采用的方案和处理结果；单列分钟不能直接作为出勤分钟。" />}
          <Space style={{ marginBottom: 16 }} wrap>
            <RangePicker
              value={range}
              onChange={(v) => { if (v && v[0] && v[1]) { setRange([v[0], v[1]]); setPage(1) } }}
              allowClear={false}
            />
            <Input.Search
              placeholder={tab === 'leave' ? '请假按日期查询' : '姓名 / 工号'}
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              allowClear
              style={{ width: 180 }}
              onSearch={(v) => { setKeyword(v); setPage(1) }}
              disabled={tab === 'leave'}
            />
            <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
          </Space>
          <Segmented
            value={tab}
            onChange={(v) => { setTab(v as TabKey); setPage(1); if (v === 'leave') { setKeyword(''); setSearchText('') } }}
            style={{ marginBottom: 16 }}
            options={Object.entries(TAB_LABEL).filter(([value]) => value !== 'leave' || canReadLeave).map(([value, label]) => ({ value, label }))}
          />
      {error != null && <ErrorState error={error} onRetry={() => void load()} />}
      {error == null && (
        <>
          {tab === 'daily' && pending.pending_count > 0 && <Alert style={{ marginBottom: 16 }} type="warning" showIcon
            message={`所选日期内有 ${pending.pending_count} 条考勤需要重算，旧结果暂不能用于工资试算。`}
            description={<Space direction="vertical"><span>{canCalculate
              ? '核对一名员工的一天，请在「排班与请假」的「排班计划」中找到对应记录，点「重算当天」。整月重算请到「考勤工作台」选择月份。'
              : '请联系考勤管理员核对排班并重新计算。'}</span>{pending.items.slice(0, 5).map((p, i) => <span key={i}>{p.employee_name} · {p.work_date}：{p.message}</span>)}</Space>} />}
          {loading || loadedKey !== queryKey ? <LoadingSkeleton /> : (
            tab === 'daily' ? (
              <VirtualizedTable
                rowKey="id"
                size="small"
                scrollLabel="考勤日报滚动区"
                viewport={{ x: 1465, y: 480 }}
                columns={dailyColumns}
                dataSource={rows}
                pagination={{ current: page, total, pageSize: 200, showSizeChanger: false, onChange: setPage, showTotal: (t) => `共 ${t} 条` }}
                locale={{ emptyText: '该区间没有考勤记录。先导入打卡数据并执行「重算」。' }}
              />
            ) : tab === 'leave' ? (
              <Table
                rowKey="id"
                size="small"
                columns={leaveColumns}
                dataSource={specials}
                pagination={{ current: page, total, pageSize: 100, showSizeChanger: false, onChange: setPage, showTotal: (t) => `共 ${t} 条` }}
                locale={{ emptyText: '该区间没有请假记录。' }}
              />
            ) : (
              <Table
                rowKey="id"
                size="small"
                columns={specialColumns}
                dataSource={specials}
                pagination={{ current: page, total, pageSize: 100, showSizeChanger: false, onChange: setPage, showTotal: (t) => `共 ${t} 条` }}
                locale={{ emptyText: `该区间没有${TAB_LABEL[tab]}记录。` }}
              />
            )
          )}
          {tab === 'daily' && (
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 8 }}>
              共 {total} 条记录，每页200条
            </Text>
          )}
        </>
      )}

      {/* 日报详情抽屉（反馈⑬） */}
      <Drawer
        title={detail ? `${detail.record.employee_name} · ${detail.record.work_date} 考勤详情` : '考勤详情'}
        open={detailOpen}
        onClose={closeDetails}
        width={560}
        destroyOnClose
      >
        {detail && (
          <>
            <Descriptions
              size="small" column={2} bordered style={{ marginBottom: 16 }}
              items={[
                { key: 'shift', label: '班次', children: detail.record.shift_name ?? '-' },
                { key: 'dept', label: '部门', children: detail.record.department_name ?? '-' },
                ...(detail.record.raw_attendance ? [{ key: 'raw', label: '原打卡工时与异常', children: `${formatDuration(detail.record.raw_attendance.actual_minutes)}；${attendanceExceptionText(detail.record.raw_attendance, detail.record.raw_punctuality)}。原卡保留；新工资试算采用已启用方案处理后的出勤，已锁定工资不改。` }] : []),
                { key: 'std', label: '标准工时', children: formatDuration(detail.record.standard_minutes) },
                { key: 'act', label: '考勤出勤', children: formatDuration(detail.record.actual_minutes) },
                { key: 'punctuality', label: '实际迟到／早退', children: actualPunctualityText(detail.record) },
                { key: 'status', label: '考勤状态', children: excTag(detail.record) },
                ...(detail.record.normal_time_basis ? [{ key: 'normal-time', label: '出勤时间怎么算', children: normalTimeText(detail.record.normal_time_basis) }] : []),
                { key: 'ot', label: '加班合计', children: formatDuration(
                    detail.record.workday_ot_minutes
                    + detail.record.restday_ot_minutes
                    + detail.record.holiday_ot_minutes) },
                { key: 'leave', label: detail.record.attendance_result ? '仍扣出勤的请假' : '请假时长', children: fmtMin(detail.record.leave_minutes) },
                ...(detail.record.attendance_result ? [{ key: 'exempt-full', label: detail.record.attendance_result.processing_kind === 'closing' ? '锁定时核定结果' : detail.record.attendance_result.processing_kind === 'public' ? '公出处理后结果' : '豁免后结果', children: detail.record.attendance_result.rest_day ? '休息班，不补工时' : detail.record.attendance_result.is_full_attendance ? '按排班全勤' : '未达到排班全勤' }] : []),
                ...(detail.record.attendance_result?.processing_kind === 'closing' ? [{ key: 'closed-absence', label: '已核定旷工时间', children: `${detail.record.attendance_result.absent_minutes ?? 0} 分钟（只计算仍无出勤依据的时间）` }] : []),
                ...(detail.record.attendance_result?.processing_kind === 'public' ? [{ key: 'unproved', label: '未计入出勤的工作时间', children: fmtMin(detail.record.attendance_result.unproved_minutes ?? 0) }] : []),
                { key: 'public-basis', label: '公出出勤依据', children: publicAttendanceNote(detail.record) },
                ...(detail.record.punch_selection_basis ?? []).map(card => ({
                  key: `normal-selection-${card.side}`, label: '普通出勤选卡',
                  children: formatPunchSelection(card),
                })),
                ...(detail.record.overtime_basis?.punch_selection ?? []).flatMap((item, index) =>
                  item.cards.map(card => ({
                    key: `overtime-selection-${index}-${card.side}`,
                    label: `加班选卡 ${selectionClock(item.interval[0])} 至 ${selectionClock(item.interval[1])}`,
                    children: formatPunchSelection(card),
                  }))),
                ...(detail.record.overtime_basis?.punch_duration_selection ?? []).map((card, index) => ({
                  key: `overtime-duration-selection-${index}`, label: '实际加班选卡',
                  children: formatPunchSelection(card),
                })),
                { key: 'outing', label: '外出单列分钟', children: publicStatisticNote(detail.record.outing_minutes, detail.record.needs_recalculation) },
                { key: 'trip', label: '出差单列分钟', children: publicStatisticNote(detail.record.trip_minutes, detail.record.needs_recalculation) },
                ...(detail.record.outing_basis ? [{ key: 'outing-basis', label: '外出计时依据', children: `${detail.record.outing_basis.execution_name}；规则存档${detail.record.outing_basis.rule_version_id}；归属版本${detail.record.outing_basis.day_version_id}；启用记录${detail.record.outing_basis.event_id}。原始时长${detail.record.outing_basis.calculation.candidate_minutes}分钟 → 封顶${detail.record.outing_basis.calculation.after_cap_minutes} → 取整${detail.record.outing_basis.calculation.after_step_minutes} → 单列${detail.record.outing_basis.calculation.trial_minutes}分钟；减少${detail.record.outing_basis.calculation.reduced_minutes}分钟，${detail.record.outing_basis.calculation.reason}；扣请假${detail.record.outing_basis.coverage.deducted_leave_minutes}分钟。${detail.record.outing_basis.basis}` }] : []),
                ...(detail.record.trip_basis ? [{ key: 'trip-basis', label: '出差计时依据', children: `${detail.record.trip_basis.execution_name}；规则存档${detail.record.trip_basis.rule_version_id}；归属版本${detail.record.trip_basis.day_version_id}；启用记录${detail.record.trip_basis.event_id}。原始时长${detail.record.trip_basis.calculation.candidate_minutes}分钟 → 封顶${detail.record.trip_basis.calculation.after_cap_minutes} → 取整${detail.record.trip_basis.calculation.after_step_minutes} → 单列${detail.record.trip_basis.calculation.trial_minutes}分钟；减少${detail.record.trip_basis.calculation.reduced_minutes}分钟，${detail.record.trip_basis.calculation.reason}；扣请假${detail.record.trip_basis.coverage.deducted_leave_minutes}分钟。${detail.record.trip_basis.basis}` }] : []),
                { key: 'day-basis', label: '考勤归属依据', children: detail.record.day_ownership_basis?.basis ?? '沿用原考勤口径' },
                { key: 'ot-compensation', label: '加班补偿', children: overtimeCompensationText(detail.record.overtime_compensation,
                  detail.record.workday_ot_minutes + detail.record.restday_ot_minutes + detail.record.holiday_ot_minutes, detail.record.needs_recalculation) },
                { key: 'ot-basis', label: '加班依据', children: detail.record.overtime_basis ? `${detail.record.overtime_basis.name}，版本${detail.record.overtime_basis.version}；原始时长${detail.record.overtime_basis.raw_minutes}分钟 → 有效${detail.record.overtime_basis.effective_minutes}分钟。${detail.record.overtime_basis.basis}` : '沿用原出勤计算方式，未使用新加班版本' },
                ...(detail.record.overtime_basis?.approval_minutes != null ? [{
                  key: 'overtime-approved-duration', label: '有效审批时段',
                  children: overtimeSourceText(detail.record.overtime_basis.approval_minutes, detail.record.overtime_basis.approval_intervals),
                }] : []),
                ...(detail.record.overtime_basis?.punch_minutes != null ? [{
                  key: 'overtime-punch-duration', label: '实际打卡加班时段',
                  children: overtimeSourceText(detail.record.overtime_basis.punch_minutes, detail.record.overtime_basis.punch_intervals),
                }] : []),
              ]}
            />
            <Text strong>打卡记录</Text>
            <Table
              rowKey="id" size="small" style={{ marginBottom: 16 }}
              pagination={false}
              locale={{ emptyText: '当天无打卡记录' }}
              dataSource={detail.punches}
              columns={[
                { title: '类型', dataIndex: 'punch_type', width: 70 },
                { title: '打卡时间', dataIndex: 'time', render: (clock, punch) => punchTimeText(clock, punch.local_timezone, punch.occurred_at) },
                { title: '来源', dataIndex: 'source_system', width: 100,
                  render: (v: string) => punchSourceLabel(v) },
                { title: '备注', dataIndex: 'remark',
                  render: (v: string | null, r) => r.revoked_at
                    ? <Space direction="vertical" size={0}><Tag>已撤销</Tag><Text>{r.revoke_reason}</Text></Space>
                    : <Space direction="vertical" size={0}>
                      <Text>{v ?? '-'}</Text>
                      {r.replaced && <Tag color="default">原始打卡，已由更正卡代替</Tag>}
                      {r.can_revoke && r.source_system === 'makeup_approval' && <AttendanceWriteButton type="link" size="small" onClick={() => revokeMakeup(detail.record.id, r)}>撤销补卡</AttendanceWriteButton>}
                    </Space> },
              ]}
            />
            {canReadLeave && <>
            <Text strong>请假记录</Text>
            <Table
              rowKey="id" size="small" style={{ marginBottom: 16 }}
              pagination={false}
              locale={{ emptyText: '当天无请假' }}
              dataSource={detail.leaves}
              columns={[
                { title: '假别', dataIndex: 'leave_type', width: 120,
                  render: (key: string, row) => leaveLabel(key, row.leave_type_label) },
                { title: '起止时间', key: 't', width: 230,
                  render: (_, r) => `${r.start_date ?? ''} ${r.start_time} 至 ${r.end_date ?? ''} ${r.end_time}` },
                { title: '状态', dataIndex: 'status', width: 80,
                  render: (s: string) => {
                    const st = LEAVE_STATUS[s] ?? { text: s, color: 'default' }
                    return <Tag color={st.color}>{st.text}</Tag>
                  } },
                { title: '事由', dataIndex: 'reason', ellipsis: true },
              ]}
            />
            </>}
            {/* W13 反馈⑦：不同类型单据分开展示明细（各自字段不同） */}
            {(() => {
              const byType = detail.specials_by_type
              return (
                <>
                  <Text strong>加班</Text>
                  <Table
                    rowKey="id" size="small" style={{ marginBottom: 16 }}
                    pagination={false}
                    locale={{ emptyText: '当天无加班记录' }}
                    dataSource={byType?.overtime ?? []}
                    columns={[
                      { title: '时段', key: 't', width: 120,
                        render: (_, r) => `${r.start_time} - ${r.end_time}` },
                      { title: '时长', key: 'h', width: 90,
                        render: (_, r) => (r.hours != null ? `${r.hours} 小时` : '-') },
                      { title: '事由', dataIndex: 'reason',
                        render: (v: string | null) => v ?? '-' },
                    ]}
                  />
                  <Text strong>出差</Text>
                  <Table
                    rowKey="id" size="small" style={{ marginBottom: 16 }}
                    pagination={false}
                    locale={{ emptyText: '当天无出差记录' }}
                    dataSource={byType?.business_trip ?? []}
                    columns={[
                      { title: '起止日期', key: 'd', width: 180,
                        render: (_, r) => `${r.start_date} ~ ${r.end_date}` },
                      { title: '目的地', dataIndex: 'destination', width: 100,
                        render: (v: string | null) => v ?? '-' },
                      { title: '事由', dataIndex: 'reason',
                        render: (v: string | null) => v ?? '-' },
                    ]}
                  />
                  <Text strong>外出</Text>
                  <Table
                    rowKey="id" size="small" style={{ marginBottom: 16 }}
                    pagination={false}
                    locale={{ emptyText: '当天无外出记录' }}
                    dataSource={byType?.outing ?? []}
                    columns={[
                      { title: '时段', key: 't', width: 120,
                        render: (_, r) => `${r.start_time} - ${r.end_time}` },
                      { title: '目的地', dataIndex: 'destination', width: 100,
                        render: (v: string | null) => v ?? '-' },
                      { title: '事由', dataIndex: 'reason',
                        render: (v: string | null) => v ?? '-' },
                    ]}
                  />
                  {canReadLeave && <>
                  <Text strong>调休</Text>
                  <Table
                    rowKey="id" size="small"
                    pagination={false}
                    locale={{ emptyText: '当天无调休记录' }}
                    dataSource={byType?.compensatory ?? []}
                    columns={[
                      { title: '起止日期', key: 'd', width: 180,
                        render: (_, r) => `${r.start_date} ~ ${r.end_date}` },
                      { title: '时长', key: 'h', width: 90,
                        render: (_, r) => (r.hours != null ? `${r.hours} 小时` : '-') },
                      { title: '事由', dataIndex: 'reason',
                        render: (v: string | null) => v ?? '-' },
                    ]}
                  />
                  </>}
                </>
              )
            })()}
          </>
        )}
      </Drawer>
    </div>
  )
}
