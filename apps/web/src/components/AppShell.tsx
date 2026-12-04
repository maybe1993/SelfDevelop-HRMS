import { canAccess } from '../utils/role-access'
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

  const isSuper = user.is_super === true

  // W14 反馈⑦：子菜单粒度的权限显隐（此前只要勾了一个考勤权限就露出全部 7 项）
  const can = (code: string) => canAccess(user, code)
  const canPortal = can('portal:access')
  const canPayrollPeriod = can('payroll:attendance_period_read') || can('payroll:attendance_period_write')
  const items = [
    ...(true ? [{ key: '/', icon: <DashboardOutlined />, label: <Link to="/">工作台</Link> }] : []),
    ...(canPortal
      ? [{ key: '/portal', icon: <UserOutlined />, label: <Link to="/portal">员工中心</Link> }]
      : []),
    ...(can('employee:read')
      ? [{
          key: '/hr',
          icon: <TeamOutlined />,
          label: '人事管理',
          children: [
            ...(can('employee:read')
              ? [{ key: '/employees', label: <Link to="/employees">员工花名册</Link> }] : []),
            ...(can('employee:read')
              ? [{ key: '/hr/roster', label: <Link to="/hr/roster">人事档案</Link> }] : []),
            ...(can('employee:read')
              ? [{ key: '/hr/contracts', label: <Link to="/hr/contracts">合同管理</Link> }] : []),
          ],
        }]
      : []),
    ...(can('payroll:read') || can('insurance:read') || can('training:read') || can('performance:read') || can('payroll:piecework_read') || can('payroll:piecework_write') || can('payroll:piecework_review') || can('payroll:piecework_price_manage') || can('payroll:document_register') || can('payroll:document_read')
      ? [{
          key: '/payroll',
          icon: <PayCircleOutlined />,
          label: '薪资管理',
          children: [
            ...(can('payroll:read')
              ? [{ key: '/payroll', label: <Link to="/payroll">算薪与方案</Link> }] : []),
            ...(can('payroll:read')
              ? [{ key: '/payroll/salary-profiles', label: <Link to="/payroll/salary-profiles">薪资档案</Link> }] : []),
            ...(can('payroll:document_register') || can('payroll:document_read')
              ? [{ key: '/payroll/source-documents', label: <Link to="/payroll/source-documents">工资原件</Link> }] : []),
            ...(can('payroll:piecework_read') || can('payroll:piecework_write') || can('payroll:piecework_review') || can('payroll:piecework_price_manage')
              ? [{ key: '/payroll/piecework', label: <Link to="/payroll/piecework">计件工资资料</Link> }] : []),
            ...(can('insurance:read')
              ? [{ key: '/insurance', label: <Link to="/insurance">社保福利</Link> }] : []),
            ...(can('performance:read') ? [{ key: '/performance', label: <Link to="/performance">绩效考核</Link> }] : []),
            ...(can('training:read')
              ? [{ key: '/training', label: <Link to="/training">培训管理</Link> }] : []),
          ],
        }]
      : []),
    ...(can('system:rbac')
      ? [{ key: '/rbac', icon: <SafetyOutlined />, label: <Link to="/rbac">角色权限</Link> }]
      : []),
    ...(can('flow:manage_actions')
      ? [{ key: '/flow/handling', icon: <AuditOutlined />, label: <Link to="/flow/handling">管理员办理审批</Link> }] : []),
    ...(can('flow:read')
      ? [{ key: '/flow', icon: <AuditOutlined />, label: <Link to="/flow">审批流程</Link> }]
      : []),
    ...(can('department:read')
      ? [{ key: '/departments', icon: <ApartmentOutlined />, label: <Link to="/departments">组织架构</Link> }]
      : []),
    ...(can('attendance:import') || can('attendance:read') || can('attendance:write') || can('attendance:overtime_rule_manage') || can('leave:read') || canPayrollPeriod
      ? [{
          key: '/attendance',
          icon: <CloudUploadOutlined />,
          label: '考勤管理',
          children: [
            ...(can('attendance:read')
              ? [{ key: '/attendance', label: <Link to="/attendance">考勤工作台</Link> }] : []),
            ...(can('attendance:read')
              ? [{ key: '/attendance/shifts', label: <Link to="/attendance/shifts">班次设置</Link> }] : []),
            ...(can('attendance:write') || can('leave:read')
              ? [{ key: '/attendance/schedule', label: <Link to="/attendance/schedule">排班与请假</Link> }] : []),
            ...(can('attendance:read')
              ? [{ key: '/attendance/records', label: <Link to="/attendance/records">考勤日报</Link> }] : []),
            ...(can('attendance:read') || can('attendance:overtime_rule_manage')
              ? [{ key: '/attendance/overtime-rules', label: <Link to="/attendance/overtime-rules">加班规则</Link> }] : []),
            ...(can('attendance:read') || canPayrollPeriod
              ? [{ key: '/attendance/settings', label: <Link to="/attendance/settings">考勤设置</Link> }] : []),
            ...(can('attendance:read')
              ? [{ key: '/attendance/reports', label: <Link to="/attendance/reports">考勤报表</Link> }] : []),
            ...(can('attendance:import')
              ? [{ key: '/attendance/import', label: <Link to="/attendance/import">考勤数据导入</Link> }] : []),
          ].filter((entry) => entry.key !== undefined),
        }]
      : []),
    // 至少保证菜单非空：啥权限都没有时留一个员工中心占位（服务端仍会拦 API）
  ]

  // W14 反馈③：高亮当前页 —— 收集**全部层级**的菜单 key（含子菜单），
  // 用最长前缀匹配。此前只匹配顶级 key，导致考勤管理下任何子页都高亮「考勤工作台」。
  const allKeys = items.flatMap((i) => [i.key as string, ...((i.children ?? []).map((c) => c.key as string))])
  const selected = allKeys
    .filter((k) => k !== undefined && k !== null && location.pathname === k
      || (k && k !== '/' && location.pathname.startsWith(k)))
    .sort((a, b) => b.length - a.length)[0]
  // 展开含当前页的父菜单
  const openKeys = items
    .filter((i) => (i.children ?? []).some((c) => c.key === selected))
    .map((i) => i.key as string)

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
          defaultOpenKeys={openKeys}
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
