import { PayrollAttendanceReview } from '../components/PayrollAttendanceReview'
import { canAccess } from '../utils/role-access'
import { CompCreditHistory } from '../components/CompCreditHistory'
import { AttendanceAccessProvider, AttendanceWriteButton, useAttendanceAccess } from '../components/AttendanceAccess'
/**
 * 考勤报表页（W13 用户反馈⑩）：考勤月报 + 假期额度两张报表。
 *
 * - 月报：员工 × 月份汇总（应/实出勤、加班三分、迟到早退、旷工缺卡、按假别请假天数），
 *   点「生成/刷新月报」从日考勤聚合（幂等）。
 * - 假期额度：员工 × 假类 × 年度额度账本（发放/已用/剩余/来源），
 *   支持「按司龄自动计算年假额度」（反馈④：年假额度有计算依据）。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert, App, Button, Card, DatePicker, Input, Segmented, Space, Table, Tag, Typography,
} from 'antd'
import { ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import {
  schedulingApi,
  type LeaveQuotaRow,
  type MonthlyReportRow,
} from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

import { ApiError, onUnauthorized, type CurrentUser } from '../api/client'
import { useCurrentPage } from '../utils/use-current-page'
import { formatDuration } from '../utils/attendance'
import { leaveLabel } from '../utils/leave-label'
import { QuotaReviewModal } from '../components/QuotaReviewModal'

const { Text } = Typography

function fmtMin(m: number): string {
  return m === 0 ? '-' : formatDuration(m)
}

const QUOTA_SOURCE: Record<string, { text: string; color: string }> = {
  manual: { text: '手工发放', color: 'default' },
  fixed: { text: '固定额度', color: 'blue' },
  tenure: { text: '按司龄计算', color: 'geekblue' },
  overtime: { text: '加班转入', color: 'orange' },
}

export default function AttendanceReportPage({ user }: { user?: CurrentUser | null }) {
  return <AttendanceAccessProvider user={user}><AttendanceReportPageContent
    canReadPeriod={canAccess(user, 'attendance:read')}
    canReadLeave={canAccess(user, 'leave:read')}
  /></AttendanceAccessProvider>
}

function AttendanceReportPageContent({ canReadPeriod, canReadLeave }: { canReadPeriod: boolean; canReadLeave: boolean }) {
  const [reviewPeriod, setReviewPeriod] = useState(false)
  const access = useAttendanceAccess()
  const canReview = access.can('quotaReview')
  const isCurrentPage = useCurrentPage()
  const sessionExpired = useRef(false)
  const readSequence = useRef(0)
  const [credits, setCredits] = useState<LeaveQuotaRow | null>(null)
  const [review, setReview] = useState<LeaveQuotaRow | null>(null)
  const [view, setView] = useState<'monthly' | 'quota'>('monthly')
  const [loading, setLoading] = useState(true)
  const [loadedKey, setLoadedKey] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [period, setPeriod] = useState(dayjs().format('YYYY-MM'))
  const [month, setMonth] = useState(dayjs())
  const [year, setYear] = useState(dayjs().year())
  const { message: toast } = App.useApp()

  const [rows, setRows] = useState<MonthlyReportRow[]>([])
  const [quotas, setQuotas] = useState<LeaveQuotaRow[]>([])

  const canReadCurrentView = view === 'monthly' ? canReadPeriod : canReadLeave
  const queryKey = JSON.stringify([view, view === 'monthly' ? period : year, keyword])
  const currentQuery = useRef(queryKey)
  currentQuery.current = queryKey

  const closeDetails = useCallback(() => {
    setCredits(null)
    setReview(null)
    setReviewPeriod(false)
  }, [])

  const expireSession = useCallback(() => {
    if (!isCurrentPage() || sessionExpired.current) return
    sessionExpired.current = true
    readSequence.current++
    closeDetails()
    setRows([])
    setQuotas([])
    setLoading(false)
    setError(new ApiError(401, { code: 'UNAUTHENTICATED', message: '登录状态已失效，请重新登录' }))
  }, [closeDetails, isCurrentPage])

  useEffect(() => onUnauthorized(expireSession), [expireSession])

  const load = useCallback(async () => {
    if (!isCurrentPage() || sessionExpired.current || currentQuery.current !== queryKey) return
    const sequence = ++readSequence.current
    const isCurrent = () => isCurrentPage() && !sessionExpired.current
      && sequence === readSequence.current && currentQuery.current === queryKey
    setError(null)
    setLoadedKey(null)
    setRows([])
    setQuotas([])
    setLoading(canReadCurrentView)
    if (!canReadCurrentView) return
    try {
      if (view === 'monthly') {
        const res = await schedulingApi.monthlyReport(period, keyword || undefined)
        if (!isCurrent()) return
        setRows(res.items.map(r => r.attendance_result ? { ...r, ...r.attendance_result, raw_actual_days: r.actual_days } : r))
      } else {
        const qs = new URLSearchParams({ year: String(year) })
        if (keyword) qs.set('keyword', keyword)
        const res = await schedulingApi.leaveQuotas(qs.toString())
        if (!isCurrent()) return
        // 调动后查询仍可能成功，但不应保留原员工的旧明细。
        closeDetails()
        setQuotas(res.items)
      }
      setLoadedKey(queryKey)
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
  }, [view, period, year, keyword, queryKey, canReadCurrentView, closeDetails, expireSession, isCurrentPage])

  useEffect(() => {
    closeDetails()
    void load()
    return () => { readSequence.current++ }
  }, [closeDetails, load])

  const generateMonthly = async () => {
    if (!isCurrentPage() || sessionExpired.current || !access.can('recalculate')) return
    setBusy(true)
    try {
      const res = await schedulingApi.generateMonthlyReport(period)
      if (!isCurrentPage() || sessionExpired.current) return
      toast.success(res.message)
      await load()
    } catch (e) {
      if (!isCurrentPage() || sessionExpired.current) return
      if (e instanceof ApiError && e.status === 401) expireSession()
      else toast.error(e instanceof Error ? e.message : '生成失败')
    } finally {
      if (isCurrentPage() && !sessionExpired.current) setBusy(false)
    }
  }

  const calcAnnual = async () => {
    if (!isCurrentPage() || sessionExpired.current || !access.can('quota')) return
    setBusy(true)
    try {
      const res = await schedulingApi.calcAnnualQuota(year)
      if (!isCurrentPage() || sessionExpired.current) return
      toast.success(res.message)
      await load()
    } catch (e) {
      if (!isCurrentPage() || sessionExpired.current) return
      if (e instanceof ApiError && e.status === 401) expireSession()
      else toast.error(e instanceof Error ? e.message : '计算失败')
    } finally {
      if (isCurrentPage() && !sessionExpired.current) setBusy(false)
    }
  }

  const monthlyColumns: ColumnsType<MonthlyReportRow> = [
    { title: '资料状态', key: 'freshness', width: 180, render: (_, r) => r.needs_refresh ? <Text type="danger">{r.refresh_message}</Text> : <Tag color="green">{r.uses_daily_closing ? '按锁定核定的日报汇总' : '已按当前资料刷新'}</Tag> },
    { title: '员工', key: 'emp', width: 140,
      render: (_, r) => (
        <Space size={4}>
          <Text strong>{r.employee_name}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.employee_no}</Text>
        </Space>
      ) },
    { title: '部门', dataIndex: 'department_name', width: 100,
      render: (v: string | null) => v ?? '-' },
    { title: '应出勤(天)', dataIndex: 'should_come_days', width: 90, align: 'right' },
    { title: '处理前折算出勤(天)', key: 'raw', width: 140, render: (_, r) => r.stored_summary_available === false ? '未保存过月报' : r.raw_actual_days == null ? '—' : r.raw_actual_days.toFixed(1) },
    { title: '折算出勤(天)', dataIndex: 'actual_days', width: 110, align: 'right',
      render: (v: number) => <Text strong>{v}</Text> },
    { title: '工作日加班', key: 'wdot', width: 100, align: 'right',
      render: (_, r) => fmtMin(r.workday_ot_minutes) },
    { title: '休息日加班', key: 'rdot', width: 100, align: 'right',
      render: (_, r) => fmtMin(r.restday_ot_minutes) },
    { title: '节假日加班', key: 'hot', width: 100, align: 'right',
      render: (_, r) => fmtMin(r.holiday_ot_minutes) },
    { title: '已记录的实际迟到', key: 'late', width: 140, align: 'right',
      render: (_, r) => r.actual_late_minutes == null
        ? <Text type="secondary">{r.late_minutes} 分钟（原统计）</Text>
        : <Text title={`原统计 ${r.late_minutes} 分钟`}>{r.actual_late_minutes} 分钟</Text> },
    { title: '已记录的实际早退', key: 'early', width: 140, align: 'right',
      render: (_, r) => r.actual_early_leave_minutes == null
        ? <Text type="secondary">{r.early_leave_minutes} 分钟（原统计）</Text>
        : <Text title={`原统计 ${r.early_leave_minutes} 分钟`}>{r.actual_early_leave_minutes} 分钟</Text> },
    { title: '旷工(天)', dataIndex: 'absent_days', width: 80, align: 'right',
      render: (v: number) => (v > 0 ? <Text type="danger">{v}</Text> : '-') },
    { title: '缺卡(天)', dataIndex: 'missing_punch_days', width: 80, align: 'right',
      render: (v: number) => (v > 0 ? <Text type="warning">{v}</Text> : '-') },
    { title: '请假明细(天)', key: 'leave', width: 220,
      render: (_, r) => {
        if (!canReadLeave) return <Text type="secondary">无权查看请假明细</Text>
        if (r.leave_days_by_type == null) return <Text type="secondary">请假明细暂不可用</Text>
        const entries = Object.entries(r.leave_days_by_type)
        if (entries.length === 0) return '-'
        return (
          <Space size={4} wrap>
            {entries.map(([k, v]) => (
              <Tag key={k} color="cyan">{leaveLabel(k, r.leave_type_labels?.[k])}: {v}</Tag>
            ))}
          </Space>
        )
      } },
  ]

  const quotaColumns: ColumnsType<LeaveQuotaRow> = [
    { title: '员工', key: 'emp', width: 140,
      render: (_, r) => (
        <Space size={4}>
          <Text strong>{(r as unknown as { employee_name?: string }).employee_name ?? r.employee_id}</Text>
        </Space>
      ) },
    { title: '假期类型', dataIndex: 'leave_type_label', width: 110 },
    { title: '额度来源年度', dataIndex: 'year', width: 105 },
    ...([
      ['已发放','granted_amount','granted_days'], ['已使用','used_amount','used_days'],
      ['审批中预占','reserved_amount','reserved_days'], ['该年度可用余额','remaining_amount','remaining_days'],
    ] as const).map(([title,field,legacyField]) => ({
      title, key:field, width:110, render:(_:unknown,r:LeaveQuotaRow) => {
        if (r.balance_unit) return r[field] == null ? '待核对' : `${r[field]} ${r.balance_unit === 'hour' ? '小时' : '天'}`
        return `${r[legacyField]} 天`
      },
    })),
    { title: '调休余额核对日期', key: 'asOf', width: 130, render: (_, r) => r.on_date ?? '—' },
    { title: '已过期未休', key: 'expired', width: 110, render: (_, r) => {
      if (r.expired_unused_minutes != null) return r.expired_unused_minutes + ' 分钟'
      return r.on_date ? '待核对' : '—'
    } },
    { title: '来源', dataIndex: 'source', width: 110,
      render: (s: string) => {
        const meta = QUOTA_SOURCE[s] ?? { text: s, color: 'default' }
        return <Tag color={meta.color}>{meta.text}</Tag>
      } },
    { title: '备注', dataIndex: 'remark', ellipsis: true,
      render: (v: string | null) => v ?? '-' },
    { title:'加班转入', key:'credits', render:(_,r)=><Button type="link" size="small" onClick={()=>setCredits(r)}>查看转入记录</Button> },
    ...(canReview ? [{ title: '历史额度', key: 'review', width: 110, render: (_: unknown, r: LeaveQuotaRow) => <AttendanceWriteButton operation="quotaReview" type="link" onClick={() => setReview(r)}>核对旧账</AttendanceWriteButton> }] : []),
  ]

  if (error instanceof ApiError && error.status === 401) return <ErrorState error={error} />
  return (
    <div style={{ padding: 24 }}>
      {view === 'monthly' && canReadPeriod && reviewPeriod && <PayrollAttendanceReview initialMonth={period} close={() => setReviewPeriod(false)} />}
      {view === 'quota' && canReadLeave && credits && <CompCreditHistory key={credits.id} id={credits.id} label={`${credits.employee_name ?? credits.employee_id} · ${credits.year}年 · ${credits.leave_type_label}`} close={()=>setCredits(null)} />}
      {view === 'quota' && canReadLeave && canReview && review && <QuotaReviewModal quotaId={review.id} label={`${review.employee_name ?? review.employee_id} · ${review.year}年 · ${review.leave_type_label}`} onClose={() => setReview(null)} onSaved={() => void load()} />}
      <PageHeader
        title="考勤报表"
        description="考勤月报和年度假期额度。请先更新考勤，再生成月报；资料变化后会提示重新刷新。"
      />
      <Space style={{ marginBottom: 16 }} wrap>
        <Segmented
          value={view}
          onChange={(v) => setView(v as 'monthly' | 'quota')}
          options={[
            { value: 'monthly', label: '考勤月报' },
            { value: 'quota', label: '假期额度' },
          ]}
        />
        {view === 'monthly' ? (
          <DatePicker
            picker="month"
            value={month}
            allowClear={false}
            onChange={(d) => {
              if (d) {
                setMonth(d)
                setPeriod(d.format('YYYY-MM'))
              }
            }}
          />
        ) : (
          <DatePicker
            picker="year"
            value={dayjs(String(year))}
            allowClear={false}
            onChange={(d) => d && setYear(d.year())}
          />
        )}
        <Input.Search
          placeholder="姓名 / 工号"
          allowClear
          style={{ width: 180 }}
          onSearch={(v) => setKeyword(v)}
        />
        {view === 'monthly' && (
          <AttendanceWriteButton operation="recalculate"
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={busy}
            onClick={() => void generateMonthly()}
          >
            生成/刷新月报
          </AttendanceWriteButton>
        )}
        {view === 'quota' && (
          <AttendanceWriteButton operation="quota"
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={busy}
            onClick={() => void calcAnnual()}
          >
            按司龄计算年假额度
          </AttendanceWriteButton>
        )}
        {view === 'monthly' && canReadPeriod && <Button onClick={() => setReviewPeriod(true)}>按工资月份核对考勤</Button>}
        <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
      </Space>
      {view === 'quota' && <Text type="secondary" style={{ display:'block', marginBottom:16 }}>调休按加班转入的年度分开列出。该年度可用余额已扣除用过、审批中预占和已过期的部分。</Text>}
      {view === 'monthly' && <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>折算出勤按累计考勤出勤工时除以8计算，保留1位小数；例如1小时折算0.1天。员工首页统计有出勤的天数，两者含义不同。处理前列保留处理前的结果供核对。</Text>}
      {view === 'monthly' && loadedKey === queryKey && rows.some(r => r.needs_refresh) && <Alert type="warning" showIcon style={{ marginBottom: 16 }}
        message="部分月报需要更新，以下仍为上次保存的结果。" description="先完成对应日期的考勤重算，再点击生成/刷新月报；月报不会自动改变工资。" />}
      <Card>
        {!canReadCurrentView ? (
          <Alert type="info" showIcon message={view === 'monthly' ? '当前账号无权查看考勤月报。' : '当前账号无权查看假期额度。'} />
        ) : error ? (
          <ErrorState error={error} onRetry={() => void load()} />
        ) : loading || loadedKey !== queryKey ? (
          <LoadingSkeleton />
        ) : view === 'monthly' ? (
          <Table
            rowKey="employee_id"
            size="small"
            columns={monthlyColumns}
            dataSource={rows}
            scroll={{ x: 1200 }}
            pagination={false}
            locale={{ emptyText: access.can('recalculate') ? '该月份还没有月报数据，请先完成考勤重算，再生成月报。' : '该月份还没有月报数据，请联系考勤管理员核对。' }}
          />
        ) : (
          <Table
            rowKey="id"
            size="small"
            columns={quotaColumns}
            dataSource={quotas}
            scroll={{ x: 1280 }}
            pagination={false}
            locale={{ emptyText: access.can('quota') ? '该年度还没有额度数据，可按司龄计算年假额度；其他调整请联系管理员。' : '该年度还没有额度数据，请联系假期管理员核对。' }}
          />
        )}
      </Card>
    </div>
  )
}
