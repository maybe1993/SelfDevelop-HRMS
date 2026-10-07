/**
 * 考勤记录总表（W11 用户反馈⑩）：全员考勤记录一页看全。
 *
 * - 日期区间 + 姓名/工号搜索 + 部门展示
 * - 「只看异常」一键过滤（旷工/缺卡/迟到/早退）
 * - 与考勤工作台（单员工视角）互补——这里是 HR 的全员视角
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Button, DatePicker, Input, Segmented, Space, Table, Tag, Typography,
} from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs, { type Dayjs } from 'dayjs'
import { schedulingApi } from '../api/scheduling'
import { ErrorState, LoadingSkeleton, PageHeader } from '../components/States'

const { Text } = Typography

const { RangePicker } = DatePicker

interface RecordRow {
  id: number
  employee_id: number
  employee_name: string
  employee_no: string
  department_name: string | null
  work_date: string
  standard_minutes: number
  actual_minutes: number
  workday_ot_minutes: number
  restday_ot_minutes: number
  holiday_ot_minutes: number
  late_minutes: number
  early_leave_minutes: number
  leave_minutes: number
  is_absent: boolean
  is_missing_punch: boolean
  exceptions: string | null
}

function fmtMin(m: number | null | undefined): string {
  if (m == null || m === 0) return '-'
  const h = Math.floor(m / 60)
  const mm = m % 60
  return h > 0 ? `${h}h${mm ? ` ${mm}m` : ''}` : `${mm}m`
}

export default function AttendanceRecordsPage() {
  const [rows, setRows] = useState<RecordRow[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [keyword, setKeyword] = useState('')
  const [filter, setFilter] = useState<string>('all')
  const [range, setRange] = useState<[Dayjs, Dayjs]>([
    dayjs().startOf('month'), dayjs().endOf('month'),
  ])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const qs = new URLSearchParams({
        start_date: range[0].format('YYYY-MM-DD'),
        end_date: range[1].format('YYYY-MM-DD'),
        page_size: '200',
      })
      if (keyword) qs.set('keyword', keyword)
      if (filter === 'exception') qs.set('exception_only', 'true')
      const res = await schedulingApi.records(qs.toString())
      setRows(res.items as RecordRow[])
      setTotal(res.total)
    } catch (e) {
      setError(e)
    } finally {
      setLoading(false)
    }
  }, [range, keyword, filter])

  useEffect(() => {
    void load()
  }, [load])

  const excTag = (r: RecordRow) => {
    const tags = []
    if (r.is_absent) tags.push(<Tag key="a" color="red">旷工</Tag>)
    if (r.is_missing_punch) tags.push(<Tag key="m" color="orange">缺卡</Tag>)
    if (r.late_minutes > 0) tags.push(<Tag key="l" color="orange">迟到{fmtMin(r.late_minutes)}</Tag>)
    if (r.early_leave_minutes > 0) tags.push(<Tag key="e" color="orange">早退{fmtMin(r.early_leave_minutes)}</Tag>)
    if (r.leave_minutes > 0) tags.push(<Tag key="lv" color="cyan">请假{fmtMin(r.leave_minutes)}</Tag>)
    if (tags.length === 0) return <Tag color="green">正常</Tag>
    return <Space size={2} wrap>{tags}</Space>
  }

  const columns: ColumnsType<RecordRow> = [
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
    { title: '实际工时', dataIndex: 'actual_minutes', width: 90, align: 'right',
      render: (v: number) => fmtMin(v) },
    { title: '加班', key: 'ot', width: 100, align: 'right',
      render: (_, r) => {
        const ot = r.workday_ot_minutes + r.restday_ot_minutes + r.holiday_ot_minutes
        return ot > 0 ? <Text type="warning">{fmtMin(ot)}</Text> : '-'
      } },
    { title: '状态', key: 'status', width: 220, render: (_, r) => excTag(r) },
  ]

  return (
    <div style={{ padding: 24 }}>
      <PageHeader
        title="考勤记录总表"
        description="全员日考勤记录：工时、加班、异常一览。数据来自「重算」后的日考勤汇总。"
      />
      {error != null && <ErrorState error={error} onRetry={() => void load()} />}
      {error == null && (
        <>
          <Space style={{ marginBottom: 16 }} wrap>
            <RangePicker
              value={range}
              onChange={(v) => v && v[0] && v[1] && setRange([v[0], v[1]])}
              allowClear={false}
            />
            <Input.Search
              placeholder="姓名 / 工号"
              allowClear
              style={{ width: 180 }}
              onSearch={(v) => setKeyword(v)}
            />
            <Segmented
              value={filter}
              onChange={(v) => setFilter(v as string)}
              options={[
                { value: 'all', label: '全部记录' },
                { value: 'exception', label: '只看异常' },
              ]}
            />
            <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
          </Space>
          {loading ? <LoadingSkeleton /> : (
            <Table
              rowKey="id"
              size="small"
              columns={columns}
              dataSource={rows}
              pagination={{ total, pageSize: 200, showTotal: (t) => `共 ${t} 条` }}
              locale={{
                emptyText: filter === 'exception'
                  ? '该区间没有异常记录。'
                  : '该区间没有考勤记录。先导入打卡数据并执行「重算」。',
              }}
            />
          )}
        </>
      )}
      <Text type="secondary" style={{ fontSize: 12 }}>
        共 {total} 条记录{total > 200 ? '（当前显示前 200 条，可用筛选缩小范围）' : ''}
      </Text>
    </div>
  )
}
