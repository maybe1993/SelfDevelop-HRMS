import type { ComponentType, PropsWithChildren } from 'react'
import { Alert } from 'antd'
import { useAttendanceAccess } from './AttendanceAccess'

/** 与服务器 require_manager 对齐：功能与全公司人员范围同时具备才加载方案。 */
export function withCompanyAttendanceScope<P extends object>(Panel: ComponentType<P>) {
  return function CompanyAttendanceScope(props: P) {
    const access = useAttendanceAccess()
    return access.can('companyWrite') ? <Panel {...props} /> : null
  }
}

export function CompanyAttendanceNotice({ children }: PropsWithChildren) {
  const access = useAttendanceAccess()
  return access.can('companyWrite') ? <>{children}</> : <Alert type="info" showIcon
    style={{ marginBottom: 16 }} message="全公司考勤方案由获授权的经办人维护"
    description="当前账号未开通这部分方案管理。如需使用，请联系管理员核对角色权限及可管理的员工范围。其他设置仍按当前权限展示。" />
}
