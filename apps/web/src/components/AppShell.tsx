/**
 * 应用外壳：导航 + 顶栏。
 * 菜单按角色隐藏（仅体验），真正的权限判定在服务端。
 */
import { useState } from 'react'
import { Layout, Menu, Avatar, Dropdown, Space, Typography, theme } from 'antd'
import {
  DashboardOutlined,
  TeamOutlined,
  ApartmentOutlined,
  CloudUploadOutlined,
  PayCircleOutlined,
  SafetyOutlined,
  AuditOutlined,
  UserOutlined,
  LogoutOutlined,
  KeyOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
} from '@ant-design/icons'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import type { CurrentUser } from '../api/client'

const { Header, Sider, Content } = Layout
const { Text } = Typography

interface Props {
  user: CurrentUser
  onLogout: () => void
  children: React.ReactNode
}

export function AppShell({ user, onLogout, children }: Props) {
  const [collapsed, setCollapsed] = useState(false)
  const location = useLocation()
  const navigate = useNavigate()
  const { token } = theme.useToken()

  const isSuper = user.roles.includes('super_admin') || user.roles.includes('system_admin')

  // 无权限的菜单直接不显示，而不是灰化——避免用户点了才知道没权限
  // 员工中心入口按权限显示：portal:access（超管也可见，便于测试，
  // 但未关联员工时页面会给出明确提示而不是报错）
  const canPortal = isSuper || user.permissions.includes('portal:access')
  const items = [
    ...(isSuper ? [{ key: '/', icon: <DashboardOutlined />, label: <Link to="/">工作台</Link> }] : []),
    ...(canPortal
      ? [{ key: '/portal', icon: <UserOutlined />, label: <Link to="/portal">员工中心</Link> }]
      : []),
    ...(isSuper || user.permissions.includes('employee:read')
      ? [{
          key: '/hr',
          icon: <TeamOutlined />,
          label: '人事管理',
          children: [
            { key: '/employees', label: <Link to="/employees">员工花名册</Link> },
            { key: '/hr/roster', label: <Link to="/hr/roster">人事档案</Link> },
            { key: '/hr/contracts', label: <Link to="/hr/contracts">合同管理</Link> },
          ],
        }]
      : []),
    ...(isSuper || user.permissions.includes('payroll:read')
      ? [{
          key: '/payroll',
          icon: <PayCircleOutlined />,
          label: '薪资管理',
          children: [
            { key: '/payroll', label: <Link to="/payroll">算薪与方案</Link> },
            { key: '/insurance', label: <Link to="/insurance">社保福利</Link> },
            { key: '/training', label: <Link to="/training">培训管理</Link> },
          ],
        }]
      : []),
    ...(isSuper || user.permissions.includes('system:rbac')
      ? [{ key: '/rbac', icon: <SafetyOutlined />, label: <Link to="/rbac">角色权限</Link> }]
      : []),
    ...(isSuper || user.permissions.includes('flow:read')
      ? [{ key: '/flow', icon: <AuditOutlined />, label: <Link to="/flow">审批流程</Link> }]
      : []),
    ...(isSuper || user.permissions.includes('department:read')
      ? [{ key: '/departments', icon: <ApartmentOutlined />, label: <Link to="/departments">组织架构</Link> }]
      : []),
    ...(isSuper || user.permissions.includes('attendance:import') || user.permissions.includes('attendance:read')
      ? [{
          key: '/attendance',
          icon: <CloudUploadOutlined />,
          label: '考勤管理',
          children: [
            { key: '/attendance', label: <Link to="/attendance">考勤工作台</Link> },
            { key: '/attendance/shifts', label: <Link to="/attendance/shifts">班次设置</Link> },
            { key: '/attendance/schedule', label: <Link to="/attendance/schedule">排班与请假</Link> },
            { key: '/attendance/records', label: <Link to="/attendance/records">考勤日报</Link> },
            { key: '/attendance/overtime-rules', label: <Link to="/attendance/overtime-rules">加班规则</Link> },
            { key: '/attendance/reports', label: <Link to="/attendance/reports">考勤报表</Link> },
            { key: '/attendance/import', label: <Link to="/attendance/import">考勤数据导入</Link> },
          ],
        }]
      : []),
  ]

  // 高亮当前页（用最长前缀匹配，避免子路由不高亮）
  const selected = items
    .map((i) => i.key)
    .filter((k) => location.pathname === k || (k !== '/' && location.pathname.startsWith(k)))
    .sort((a, b) => b.length - a.length)[0]

  const handleLogout = async () => {
    try {
      const { authApi } = await import('../api/client')
      await authApi.logout()
    } catch {
      // 即使登出接口失败也要清理本地状态，避免用户被困在界面里
    }
    onLogout()
    navigate('/login', { replace: true })
  }

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider
        collapsible
        collapsed={collapsed}
        trigger={null}
        width={216}
        theme="light"
        style={{ borderRight: `1px solid ${token.colorBorderSecondary}` }}
      >
        <div
          style={{
            height: 56,
            display: 'flex',
            alignItems: 'center',
            justifyContent: collapsed ? 'center' : 'flex-start',
            padding: collapsed ? 0 : '0 20px',
            fontWeight: 600,
            color: token.colorPrimary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            borderBottom: `1px solid ${token.colorBorderSecondary}`,
          }}
        >
          {collapsed ? 'HR' : '人事管理系统'}
        </div>
        <Menu
          mode="inline"
          selectedKeys={selected ? [selected] : []}
          items={items}
          style={{ borderInlineEnd: 'none', paddingTop: 8 }}
        />
      </Sider>

      <Layout>
        <Header
          style={{
            background: token.colorBgContainer,
            padding: '0 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            borderBottom: `1px solid ${token.colorBorderSecondary}`,
            height: 56,
            lineHeight: '56px',
          }}
        >
          <Space>
            <span
              onClick={() => setCollapsed(!collapsed)}
              style={{ cursor: 'pointer', fontSize: 16 }}
              data-testid="toggle-sider"
              aria-label={collapsed ? '展开菜单' : '收起菜单'}
            >
              {collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            </span>
            <Text type="secondary" style={{ fontSize: 13 }}>
              {isSuper ? '超级管理员' : '员工'}
            </Text>
          </Space>

          <Dropdown
            menu={{
              items: [
                { key: 'pwd', icon: <KeyOutlined />, label: '修改密码' },
                { type: 'divider' },
                { key: 'logout', icon: <LogoutOutlined />, label: '退出登录', danger: true },
              ],
              onClick: ({ key }) => {
                if (key === 'logout') void handleLogout()
                if (key === 'pwd') navigate('/change-password')
              },
            }}
          >
            <Space style={{ cursor: 'pointer' }} data-testid="user-menu">
              <Avatar size="small" icon={<UserOutlined />} />
              <span>{user.username}</span>
            </Space>
          </Dropdown>
        </Header>

        <Content style={{ padding: 20, background: token.colorBgLayout }}>
          {children}
        </Content>
      </Layout>
    </Layout>
  )
}
