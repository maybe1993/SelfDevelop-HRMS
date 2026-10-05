/**
 * 工作台：登录后的第一屏。
 * 目标是让人一眼看到「今天要处理什么」，而不是罗列所有菜单。
 */
import { Card, Col, Row, Statistic, Typography, Space, Button, Empty, Tag } from 'antd'
import {
  TeamOutlined, ApartmentOutlined, ClockCircleOutlined, FileTextOutlined,
} from '@ant-design/icons'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { orgApi } from '../api/client'
import { LoadingSkeleton, PageHeader } from '../components/States'
import type { CurrentUser } from '../api/client'

const { Text } = Typography

export default function DashboardPage({ user }: { user: CurrentUser }) {
  const [stats, setStats] = useState<{ employees: number; departments: number } | null>(null)
  const [loading, setLoading] = useState(true)
  const navigate = useNavigate()

  useEffect(() => {
    let cancelled = false
    Promise.all([
      orgApi.listEmployees({ page_size: 1 }),
      orgApi.listDepartments(),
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
    return () => { cancelled = true }
  }, [])

  const isSuper = user.roles.includes('super_admin') || user.roles.includes('system_admin')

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
              <Card hoverable onClick={() => navigate('/employees')} data-testid="stat-employees">
                <Statistic
                  title="可见员工"
                  value={stats?.employees ?? 0}
                  prefix={<TeamOutlined />}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8}>
              <Card hoverable onClick={() => navigate('/departments')} data-testid="stat-departments">
                <Statistic
                  title="部门数"
                  value={stats?.departments ?? 0}
                  prefix={<ApartmentOutlined />}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8}>
              <Card>
                <Statistic title="我的待办" value={0} prefix={<ClockCircleOutlined />} />
              </Card>
            </Col>
          </Row>

          <Card title="快捷入口" style={{ marginBottom: 16 }}>
            <Space wrap>
              <Button icon={<TeamOutlined />} onClick={() => navigate('/employees')}>
                员工花名册
              </Button>
              <Button icon={<ApartmentOutlined />} onClick={() => navigate('/departments')}>
                组织架构
              </Button>
            </Space>
          </Card>

          <Card title="待办事项" data-testid="todo-section">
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
          </Card>

          <Card size="small" style={{ marginTop: 16 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              <FileTextOutlined /> 系统版本 0.1.0 ·
              当前阶段：系统基座与审批引擎。考勤、薪资等模块按计划逐步上线。
            </Text>
          </Card>
        </>
      )}
    </div>
  )
}
