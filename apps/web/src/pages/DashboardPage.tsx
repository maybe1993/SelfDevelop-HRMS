import { accessSignature, canAccess } from '../utils/role-access'
import { requestTitle, requestTypeLabel } from '../utils/request-labels'
/**
 * 工作台：登录后的第一屏。
 * 目标是让人一眼看到「今天要处理什么」，而不是罗列所有菜单。
 *
 * W10：待办事项卡接通真实数据（/my/todo）——审批人（含未关联员工的
 * 管理员账号）在工作台即可看到并处理待办，不再依赖员工中心。
 */
import { Alert, Card, Col, Row, Statistic, Typography, Space, Button, Empty, Tag, App, Input } from 'antd'
import {
  TeamOutlined, ApartmentOutlined, ClockCircleOutlined, FileTextOutlined,
  CheckOutlined, CloseOutlined,
} from '@ant-design/icons'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { orgApi } from '../api/client'
import { makeupTargetText, portalApi, type TodoItem } from '../api/portal'
import { LoadingSkeleton, PageHeader } from '../components/States'
import type { CurrentUser } from '../api/client'

const { Text } = Typography

const FLOW_TAG: Record<string, { color: string; text: string }> = {
  leave: { color: 'blue', text: '请假' },
  overtime: { color: 'orange', text: '加班' },
  business_trip: { color: 'purple', text: '出差' },
  outing: { color: 'geekblue', text: '外出' },
  punch_correction: { color: 'cyan', text: '补卡' },
  makeup: { color: 'cyan', text: '补卡' },
}

export default function DashboardPage({ user }: { user: CurrentUser }) {
  return <DashboardContent key={accessSignature(user)} user={user} />
}

function DashboardContent({ user }: { user: CurrentUser }) {
  const [stats, setStats] = useState<{ employees: number; departments: number } | null>(null)
  const [loading, setLoading] = useState(true)
  const [todos, setTodos] = useState<TodoItem[]>([])
  const [todoLoading, setTodoLoading] = useState(false)
  const [todoError, setTodoError] = useState(false)
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()
  const { message: toast, modal } = App.useApp()
  const latestUser = useRef(user); latestUser.current = user
  const generation = useRef(0)
  const confirmations = useRef(new Set<{ destroy: () => void }>())
  const signature = accessSignature(user)

  useEffect(() => () => {
    generation.current += 1
    confirmations.current.forEach(handle => handle.destroy())
    confirmations.current.clear()
  }, [signature])

  const loadTodos = useCallback(async () => {
    const request = ++generation.current
    setTodos([]); setTodoError(false); setTodoLoading(canAccess(user, 'portal:access'))
    if (!canAccess(user, 'portal:access')) return
    try {
      const result = await portalApi.todo()
      if (request === generation.current) setTodos(result)
    } catch {
      if (request === generation.current) { setTodos([]); setTodoError(true) }
    } finally {
      if (request === generation.current) setTodoLoading(false)
    }
  }, [signature])

  useEffect(() => {
    let cancelled = false
    Promise.all([
      canAccess(user, 'employee:read') ? orgApi.listEmployees({ page_size: 1 }) : Promise.resolve({ total: 0 }),
      canAccess(user, 'department:read') ? orgApi.listDepartments() : Promise.resolve([]),
    ])
      .then(([emp, dept]) => {
        if (!cancelled) setStats({ employees: emp.total, departments: dept.length })
      })
      .catch(() => {
        // 统计失败不阻塞页面，其余卡片照常显示
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    void loadTodos()
    return () => { cancelled = true }
  }, [loadTodos, user])

  const actTodo = (nodeId: number, action: 'approve' | 'reject') => {
    if (!canAccess(latestUser.current, 'portal:access')) return
    const owner = accessSignature(latestUser.current)
    let comment = ''
    const handle = modal.confirm({
      title: action === 'approve' ? '通过该申请？' : '驳回该申请？',
      content: (
        <Input.TextArea
          rows={2}
          placeholder={action === 'reject' ? '驳回原因（建议填写）' : '审批意见（可选）'}
          onChange={(e) => { comment = e.target.value }}
          style={{ marginTop: 8 }}
        />
      ),
      okText: action === 'approve' ? '通过' : '驳回',
      okButtonProps: { danger: action === 'reject' },
      onOk: async () => {
        if (accessSignature(latestUser.current) !== owner || !canAccess(latestUser.current, 'portal:access')) return
        setBusy(true)
        try {
          const res = await portalApi.actTodo(nodeId, { action, comment: comment || undefined })
          if (accessSignature(latestUser.current) !== owner) return
          toast.success(res.message)
          await loadTodos()
        } catch (e) {
          if (accessSignature(latestUser.current) === owner) toast.error(e instanceof Error ? e.message : '操作失败')
        } finally {
          setBusy(false)
        }
      },
    })
    confirmations.current.add(handle)
  }

  const isSuper = user.is_super === true

  return (
    <div>
      <PageHeader
        title={`你好，${user.username}`}
        description={
          isSuper ? '你当前拥有超级管理员权限' : '这里是你的工作台'
        }
      />

      {loading ? (
        <Card><LoadingSkeleton rows={3} /></Card>
      ) : (
        <>
          <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
            <Col xs={12} sm={8}>
              <Card hoverable onClick={() => { if (canAccess(user, 'employee:read')) navigate('/employees') }} data-testid="stat-employees">
                <Statistic
                  title="可见员工"
                  value={stats?.employees ?? 0}
                  prefix={<TeamOutlined />}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8}>
              <Card hoverable onClick={() => { if (canAccess(user, 'department:read')) navigate('/departments') }} data-testid="stat-departments">
                <Statistic
                  title="部门数"
                  value={stats?.departments ?? 0}
                  prefix={<ApartmentOutlined />}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8}>
              <Card>
                <Statistic title="我的待办" value={todoError || todoLoading ? '待核对' : todos.length} prefix={<ClockCircleOutlined />} />
              </Card>
            </Col>
          </Row>

          <Card title="快捷入口" style={{ marginBottom: 16 }}>
            <Space wrap>
              {canAccess(user, 'employee:read') && <Button icon={<TeamOutlined />} onClick={() => navigate('/employees')}>
                员工花名册
              </Button>}
              {canAccess(user, 'department:read') && <Button icon={<ApartmentOutlined />} onClick={() => navigate('/departments')}>
                组织架构
              </Button>}
            </Space>
          </Card>

          <Card title="待办事项" data-testid="todo-section">
            {todoError ? <Alert type="error" showIcon message="待办暂时无法读取，请重试后再确认是否有待处理申请。"
              action={<Button onClick={() => void loadTodos()}>重试</Button>} />
              : todoLoading ? <LoadingSkeleton rows={2} /> : todos.length === 0 ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  <Space direction="vertical" size={2}>
                    <Text>暂无待处理事项</Text>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      请假、加班、补卡等审批将在此显示
                    </Text>
                  </Space>
                }
              />
            ) : (
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                {todos.map((t) => (
                  <Card key={t.node_id} size="small">
                    <Space direction="vertical" size={4} style={{ width: '100%' }}>
                      <Space wrap>
                        <Tag color={FLOW_TAG[t.business_type]?.color ?? 'default'}>
                          {requestTypeLabel(t.business_type)}
                        </Tag>
                        <Text strong>{requestTitle(t.business_type, t.form?.title)}</Text>
                        <Text type="secondary" style={{ fontSize: 12 }}>{t.node_name}</Text>
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          申请人：{typeof t.form?.applicant_name === "string" ? t.form.applicant_name : `#${t.applicant_id}`}
                        </Text>
                      </Space>
                      {t.business_type === 'business_trip' && <Text type="secondary" style={{ fontSize: 12 }}>目的地：{String(t.form?.destination ?? '待核对')}；{t.form?.time_mode === 'specified' ? `申报时段：${t.form.start_date} ${t.form.start_time} 至 ${t.form.end_date} ${t.form.end_time}（上海时间，单列分钟以日报核对为准）` : `旧单仅日期：${t.form?.start_date} 至 ${t.form?.end_date}；如需申报时刻请另发新单`}</Text>}
                      {t.business_type === 'leave' && typeof t.form?.days === 'string' && (
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          起止：{String(t.form.start_date ?? '')} {String(t.form.start_time ?? '')} 至 {String(t.form.end_date ?? '')} {String(t.form.end_time ?? '')}；按规则计算 {t.form.days} 天
                        </Text>
                      )}
                      {t.business_type === 'makeup' && (
                        <Text type="secondary" style={{ fontSize: 12 }}>{makeupTargetText(t.form)}</Text>
                      )}
                      {typeof t.form?.note === 'string' && (
                        <Text type="secondary" style={{ fontSize: 12 }}>说明：{t.form.note}</Text>
                      )}
                      <Space>
                        <Button
                          size="small" type="primary" icon={<CheckOutlined />}
                          disabled={busy}
                          onClick={() => actTodo(t.node_id, 'approve')}
                        >
                          通过
                        </Button>
                        <Button
                          size="small" danger icon={<CloseOutlined />}
                          disabled={busy}
                          onClick={() => actTodo(t.node_id, 'reject')}
                        >
                          驳回
                        </Button>
                      </Space>
                    </Space>
                  </Card>
                ))}
              </Space>
            )}
          </Card>

          <Card size="small" style={{ marginTop: 16 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              <FileTextOutlined /> 使用中遇到问题，请联系公司人事部门或系统管理员。
            </Text>
          </Card>
        </>
      )}
    </div>
  )
}
