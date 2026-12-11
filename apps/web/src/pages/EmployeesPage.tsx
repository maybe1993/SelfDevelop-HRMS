/**
 * 员工花名册页。
 * 易用性要点（规范 §2）：常用筛选直接可见、搜索防抖、
 * 记住上次筛选条件、空状态四态区分、敏感字段脱敏展示。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Button, Card, Input, Select, Space, Table, Tag, App,
} from 'antd'
import { ReloadOutlined, SearchOutlined, ClearOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { orgApi, type Employee } from '../api/client'
import {
  ErrorState, FirstRunEmpty, LoadingSkeleton, NoResultEmpty, PageHeader,
} from '../components/States'

const STATUS_LABEL: Record<string, { text: string; color: string }> = {
  probation: { text: '试用期', color: 'orange' },
  active: { text: '在职', color: 'green' },
  left: { text: '已离职', color: 'default' },
}

const FILTER_KEY = 'hrms.filters.employees'

interface Filters {
  keyword: string
  status?: string
  department_id?: number
  page: number
  page_size: number
}

export default function EmployeesPage() {
  const [rows, setRows] = useState<Employee[]>([])
  const [total, setTotal] = useState(0)
  const [filters, setFilters] = useState<Filters>({ keyword: '', page: 1, page_size: 20 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<unknown>(null)
  const [keywordInput, setKeywordInput] = useState('')
  const [departments, setDepartments] = useState<{ id: number; name: string }[]>([])
  const [firstLoadDone, setFirstLoadDone] = useState(false)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const { message } = App.useApp()

  // 记住上次筛选条件（按规范 §2.1）
  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(FILTER_KEY)
      if (saved) {
        const parsed = JSON.parse(saved) as Filters
        setFilters(parsed)
        setKeywordInput(parsed.keyword ?? '')
      }
    } catch {
      // 读取失败用默认值，不阻塞页面
    }
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await orgApi.listEmployees(filters)
      setRows(data.items)
      setTotal(data.total)
    } catch (e) {
      setError(e)
      if (e instanceof Error && 'status' in e && (e as { status: number }).status === 403) {
        message.error('无权查看员工列表。请联系系统管理员核对员工查看权限和人员范围。')
      }
    } finally {
      setLoading(false)
      setFirstLoadDone(true)
    }
  }, [filters, message])

  useEffect(() => {
    void load()
    try {
      sessionStorage.setItem(FILTER_KEY, JSON.stringify(filters))
    } catch {
      // 隐私模式下写入失败可忽略
    }
  }, [load, filters])

  useEffect(() => {
    orgApi
      .listDepartments()
      .then((d) => setDepartments(d.map((x) => ({ id: x.id, name: x.name }))))
      .catch(() => {
        // 部门下拉加载失败不阻塞主列表
      })
  }, [])

  // 搜索防抖 300ms，避免每键请求
  const onKeywordChange = (value: string) => {
    setKeywordInput(value)
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => {
      setFilters((f) => ({ ...f, keyword: value, page: 1 }))
    }, 300)
  }

  const resetFilters = () => {
    setKeywordInput('')
    setFilters({ keyword: '', page: 1, page_size: 20 })
  }

  const hasFilter = Boolean(filters.keyword || filters.status || filters.department_id)

  const columns: ColumnsType<Employee> = useMemo(
    () => [
      { title: '工号', dataIndex: 'employee_no', width: 110, fixed: 'left' },
      { title: '姓名', dataIndex: 'name', width: 110, fixed: 'left' },
      {
        title: '状态',
        dataIndex: 'status',
        width: 100,
        render: (v: string) => {
          const s = STATUS_LABEL[v] ?? { text: v, color: 'default' }
          return <Tag color={s.color}>{s.text}</Tag>
        },
      },
      {
        title: '入职日期',
        dataIndex: 'hire_date',
        width: 130,
        render: (v: string | null) => (v === '***' ? '***' : v ? new Date(v).toLocaleDateString('zh-CN') : '—'),
      },
    ],
    [],
  )

  return (
    <Card>
      <PageHeader
        title="员工花名册"
        description="仅显示当前账号有权查看的员工"
        extra={
          <Button icon={<ReloadOutlined />} onClick={() => void load()}>
            刷新
          </Button>
        }
      />

      {/* 常用筛选直接可见，其余收进更多 */}
      <Space wrap style={{ marginBottom: 16 }}>
        <Input
          allowClear
          prefix={<SearchOutlined />}
          placeholder="搜索工号或姓名"
          value={keywordInput}
          onChange={(e) => onKeywordChange(e.target.value)}
          style={{ width: 240 }}
          data-testid="employee-search"
        />
        <Select
          allowClear
          placeholder="全部状态"
          style={{ width: 130 }}
          value={filters.status}
          onChange={(v) => setFilters((f) => ({ ...f, status: v, page: 1 }))}
          options={[
            { value: 'probation', label: '试用期' },
            { value: 'active', label: '在职' },
            { value: 'left', label: '已离职' },
          ]}
        />
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="全部部门"
          style={{ width: 180 }}
          value={filters.department_id}
          onChange={(v) => setFilters((f) => ({ ...f, department_id: v, page: 1 }))}
          options={departments.map((d) => ({ value: d.id, label: d.name }))}
        />
        {hasFilter && (
          <Button icon={<ClearOutlined />} onClick={resetFilters} data-testid="clear-filters">
            清空筛选
          </Button>
        )}
      </Space>

      {loading && !firstLoadDone ? (
        <LoadingSkeleton rows={6} />
      ) : error ? (
        <ErrorState error={error} onRetry={() => void load()} />
      ) : (
        <Table
          rowKey="id"
          columns={columns}
          dataSource={rows}
          loading={loading}
          scroll={{ x: 600 }}
          locale={{
            emptyText: hasFilter ? (
              <NoResultEmpty keyword={filters.keyword} onReset={resetFilters} />
            ) : (
              <FirstRunEmpty
                title="还没有员工档案"
                description="创建第一位员工后，这里会显示花名册"
              />
            ),
          }}
          pagination={{
            current: filters.page,
            pageSize: filters.page_size,
            total,
            showSizeChanger: true,
            pageSizeOptions: [20, 50, 100],
            showTotal: (t) => `共 ${t} 条`,
            onChange: (page, pageSize) =>
              setFilters((f) => ({ ...f, page, page_size: pageSize })),
          }}
        />
      )}
    </Card>
  )
}
