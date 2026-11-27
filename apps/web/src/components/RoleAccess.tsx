import { createContext, useContext, useEffect, useRef, type PropsWithChildren } from 'react'
import { App, Button, Modal, type ButtonProps, type ModalProps, type ModalFuncProps } from 'antd'
import type { CurrentUser } from '../api/client'
import { accessSignature, canAccess } from '../utils/role-access'
import { ForbiddenState } from './States'

const Context = createContext<{ user?: CurrentUser | null; permission: string }>({ permission: '' })
export function RoleAccessProvider({ user, permission, read, children }: PropsWithChildren<{
  user?: CurrentUser | null; permission: string; read: string
}>) {
  if (!canAccess(user, read)) return <ForbiddenState permission={read} />
  return <Context.Provider key={accessSignature(user)} value={{ user, permission }}>
    <App>{children}</App>
  </Context.Provider>
}
export function useRoleAccess() {
  const context = useContext(Context)
  return { can: (permission = context.permission) => canAccess(context.user, permission) }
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
  useEffect(() => () => { handles.current.forEach(h => h.destroy()); handles.current.clear() }, [])
  return { confirm: (config: ModalFuncProps, permission?: string) => {
    if (!current.current.can(permission)) return
    const handle = modal.confirm({ ...config, onOk: () => {
      if (current.current.can(permission)) return config.onOk?.()
    } })
    handles.current.add(handle)
    return handle
  } }
}
