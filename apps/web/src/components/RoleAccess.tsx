import { createContext, useContext, useEffect, useRef, type PropsWithChildren } from 'react'
import { App, Button, Modal, type ButtonProps, type ModalProps, type ModalFuncProps } from 'antd'
import type { CurrentUser } from '../api/client'
import { accessSignature, canAccess, canViewField } from '../utils/role-access'
import { ForbiddenState } from './States'

type WriteField = { code: string; context: string; permissions?: string[] }
const Context = createContext<{ user?: CurrentUser | null; permission: string; writeField?: WriteField }>({ permission: '' })
export function RoleAccessProvider({ user, permission, read, writeField, children }: PropsWithChildren<{
  user?: CurrentUser | null; permission: string; read: string
  writeField?: WriteField
}>) {
  if (!canAccess(user, read)) return <ForbiddenState permission={read} />
  return <Context.Provider key={accessSignature(user)} value={{ user, permission, writeField }}>
    <App>{children}</App>
  </Context.Provider>
}
export function useRoleAccess() {
  const context = useContext(Context)
  return {
    isAssigned: (permission: string) => context.user?.permissions.includes(permission) === true,
    canView: (code: string, entry: string) => canViewField(context.user, code, entry),
    can: (permission = context.permission) => {
      const field = context.writeField
      const needsField = field && (field.permissions ?? [context.permission]).includes(permission)
      return canAccess(context.user, permission) && (!field || !needsField || canViewField(context.user, field.code, field.context))
    },
  }
}
export function RoleOnly({ children }: PropsWithChildren) {
  return useRoleAccess().can() ? <>{children}</> : null
}
export function RoleButton({ permission, onClick, ...props }: ButtonProps & { permission?: string }) {
  const access = useRoleAccess()
  const current = useRef(access); current.current = access
  if (!access.can(permission)) return null
  return <Button {...props} onClick={event => { if (current.current.can(permission)) onClick?.(event) }} />
}
export function RoleModal({ permission, open, onOk, ...props }: ModalProps & { permission?: string }) {
  const access = useRoleAccess()
  const current = useRef(access); current.current = access
  return <Modal {...props} open={!!open && access.can(permission)} onOk={event => {
    if (current.current.can(permission)) onOk?.(event)
  }} />
}
export function useRoleConfirm() {
  const { modal } = App.useApp()
  const access = useRoleAccess()
  const current = useRef(access); current.current = access
  const handles = useRef(new Set<{ destroy: () => void }>())
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false; handles.current.forEach(h => h.destroy()); handles.current.clear() } }, [])
  return { confirm: (config: ModalFuncProps, permission?: string) => {
    if (!alive.current || !current.current.can(permission)) return
    const handle = modal.confirm({ ...config, onOk: () => {
      if (alive.current && current.current.can(permission)) return config.onOk?.()
    } })
    handles.current.add(handle)
    return handle
  } }
}
