import { accessSignature } from './utils/role-access'
import { Routes, Route, Navigate, useNavigate, useLocation } from 'react-router-dom'
import { useEffect, useLayoutEffect, useState } from 'react'
import { Spin } from 'antd'
import { AppShell } from './components/AppShell'
import LoginPage from './pages/LoginPage'
import DashboardPage from './pages/DashboardPage'
import EmployeesPage from './pages/EmployeesPage'
import DepartmentsPage from './pages/DepartmentsPage'
import AttendanceImportPage from './pages/AttendanceImportPage'
import AttendanceWorkbenchPage from './pages/AttendanceWorkbenchPage'
import HrRosterPage from './pages/HrRosterPage'
import ContractManagePage from './pages/ContractManagePage'
import AttendanceRecordsPage from './pages/AttendanceRecordsPage'
import ShiftSettingsPage from './pages/ShiftSettingsPage'
import PayrollPage from './pages/PayrollPage'
import PieceworkPage from './pages/PieceworkPage'
import SalaryProfilesPage from './pages/SalaryProfilesPage'
import PayrollSourceDocumentsPage from './pages/PayrollSourceDocumentsPage'
import InsurancePage from './pages/InsurancePage'
import TrainingPage from './pages/TrainingPage'
import PerformancePage from './pages/PerformancePage'
import PortalPage from './pages/PortalPage'
import RbacPage from './pages/RbacPage'
import ApprovalHandlingPage from './pages/ApprovalHandlingPage'
import FlowConfigPage from './pages/FlowConfigPage'
import SchedulePage from './pages/SchedulePage'
import AttendanceReportPage from './pages/AttendanceReportPage'
import OvertimeRulePage from './pages/OvertimeRulePage'
import AttendanceSettingsPage from './pages/AttendanceSettingsPage'
import ChangePasswordPage from './pages/ChangePasswordPage'
import ForbiddenPage from './pages/ForbiddenPage'
import { authApi, watchPageSession, onUnauthorized, onPasswordChangeRequired, type CurrentUser } from './api/client'

export default function App() {
  const [user, setUser] = useState<CurrentUser | null>(null)
  const [booting, setBooting] = useState(true)
  const navigate = useNavigate()
  const location = useLocation()

  useEffect(() => onPasswordChangeRequired(() => {
    setUser((current) => current ? { ...current, must_change_password: true } : current)
  }), [])

  useLayoutEffect(() => {
    if (user) return watchPageSession()
  }, [user])

  // 启动时校验会话
  useEffect(() => {
    let cancelled = false
    authApi
      .me()
      .then((u) => {
        if (!cancelled) setUser(u)
      })
      .catch(() => {
        if (!cancelled) setUser(null)
      })
      .finally(() => {
        if (!cancelled) setBooting(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  // 会话失效时统一跳登录，并记住原路径便于回跳
  useEffect(() => {
    return onUnauthorized(() => {
      setUser(null)
      const from = location.pathname + location.search
      if (from !== '/login') {
        navigate(`/login?redirect=${encodeURIComponent(from)}`, { replace: true })
      }
    })
  }, [navigate, location])

  if (booting) {
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
        }}
        data-testid="app-booting"
      >
        <Spin size="large" tip="正在加载…">
          <div style={{ padding: 32 }} />
        </Spin>
      </div>
    )
  }

  if (!user) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage onSuccess={setUser} />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    )
  }

  if (user.must_change_password && location.pathname !== '/change-password') {
    return <Navigate to="/change-password" replace />
  }

  return (
    <Routes>
      <Route path="/login" element={<Navigate to="/" replace />} />
      <Route path="/change-password" element={<ChangePasswordPage onSuccess={() => setUser(null)} required={Boolean(user.must_change_password)} />} />
      <Route
        path="*"
        element={
          <AppShell key={accessSignature(user)} user={user} onLogout={() => setUser(null)}>
            <Routes>
              <Route path="/" element={<DashboardPage user={user} />} />
              <Route path="/employees" element={<EmployeesPage />} />
              <Route path="/departments" element={<DepartmentsPage user={user} />} />
              <Route path="/attendance/import" element={<AttendanceImportPage user={user} />} />
              <Route path="/attendance" element={<AttendanceWorkbenchPage user={user} />} />
              <Route path="/attendance/schedule" element={<SchedulePage user={user} />} />
              <Route path="/hr/roster" element={<HrRosterPage user={user} />} />
              <Route path="/hr/contracts" element={<ContractManagePage user={user} />} />
              <Route path="/attendance/records" element={<AttendanceRecordsPage user={user} />} />
              <Route path="/attendance/shifts" element={<ShiftSettingsPage user={user} />} />
              <Route path="/attendance/reports" element={<AttendanceReportPage user={user} />} />
              <Route path="/attendance/overtime-rules" element={<OvertimeRulePage user={user} />} />
              <Route path="/attendance/settings" element={<AttendanceSettingsPage user={user} />} />
              <Route path="/payroll" element={<PayrollPage user={user} />} />
              <Route path="/payroll/piecework" element={<PieceworkPage user={user} />} />
              <Route path="/payroll/salary-profiles" element={<SalaryProfilesPage user={user} />} />
              <Route path="/payroll/source-documents" element={<PayrollSourceDocumentsPage user={user} />} />
              <Route path="/insurance" element={<InsurancePage user={user} />} />
              <Route path="/training" element={<TrainingPage user={user} />} />
              <Route path="/performance" element={<PerformancePage user={user} />} />
              <Route path="/portal" element={<PortalPage user={user} />} />
              <Route path="/rbac" element={<RbacPage user={user} />} />
              <Route path="/flow/handling" element={<ApprovalHandlingPage user={user} />} />
              <Route path="/flow" element={<FlowConfigPage user={user} />} />
              <Route path="/403" element={<ForbiddenPage />} />
            </Routes>
          </AppShell>
        }
      />
    </Routes>
  )
}
