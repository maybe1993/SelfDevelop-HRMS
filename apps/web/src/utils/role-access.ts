import type { CurrentUser } from '../api/client'

// 管理员身份由服务器返回，角色名称本身不授予任何权限。
export function canAccess(user: CurrentUser | null | undefined, permission: string): boolean {
  return !!user && (user.is_super === true || user.permissions.includes(permission))
}
export function accessSignature(user: CurrentUser | null | undefined): string {
  return JSON.stringify([user?.user_id ?? null, user?.employee_id ?? null, user?.is_super === true,
    [...(user?.roles ?? [])].sort(), [...(user?.permissions ?? [])].sort(), user?.data_scope_unrestricted === true,
    user?.field_visibility ?? {}])
}

export function canViewField(user: CurrentUser | null | undefined, code: string, context: string): boolean {
  return !!user && (user.is_super === true || user.field_visibility?.[code]?.[context] === 'visible')
}
