import type { ReactElement } from 'react'
import { render, type RenderOptions } from '@testing-library/react'
import { AttendanceAccessProvider } from '../components/AttendanceAccess'
export const attendanceTestWriter = { user_id: 1, username: 'test-writer', employee_id: null, roles: [], data_scope_unrestricted: true, permissions: ['attendance:read', 'attendance:write', 'attendance:calculate'] }
export const overtimeRuleTestManager = { ...attendanceTestWriter, permissions: [...attendanceTestWriter.permissions, 'attendance:overtime_rule_manage'] }
// 旧功能用例明确在有权限的管理账号下运行；权限反例自行指定账号。
export function renderAttendance(ui: ReactElement, options?: Omit<RenderOptions, 'wrapper'>) {
  return render(ui, { ...options, wrapper: ({ children }) => <AttendanceAccessProvider user={attendanceTestWriter}>{children}</AttendanceAccessProvider> })
}
