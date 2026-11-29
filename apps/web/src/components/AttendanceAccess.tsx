import { createContext, useContext, useEffect, useMemo, useRef, type PropsWithChildren } from 'react'
import { App, Button, Modal, type ButtonProps, type ModalProps, type ModalFuncProps } from 'antd'
import type { CurrentUser } from '../api/client'

import { accessSignature } from '../utils/role-access'

type Operation = 'write' | 'calculate' | 'import' | 'recalculate' | 'quota' | 'quotaReview' | 'companyWrite' | 'companyCalculate' | 'catalog'
type Access = { can: (operation: Operation) => boolean }
const Context = createContext<Access>({ can: () => false })

export function AttendanceAccessProvider({ user, children }: PropsWithChildren<{ user?: CurrentUser | null }>) {
  const signature = accessSignature(user)
  const access = useMemo(() => {
    const [, admin, , permissions, company] = JSON.parse(signature) as [number | null, boolean, string[], string[], boolean]
    const write = admin || permissions.includes('attendance:write')
    const calculate = write && (admin || permissions.includes('attendance:calculate'))
    const importData = admin || permissions.includes('attendance:import')
    const recalculate = admin || permissions.includes('attendance:calculate')
    const quota = admin || permissions.includes('leave:write')
    const quotaReview = quota && (admin || permissions.includes('leave:read'))
    const companyWrite = write && (admin || company)
    const companyCalculate = calculate && (admin || company)
    const catalog = admin || permissions.includes('attendance:read') || permissions.includes('portal:access')
    return { can: (operation: Operation) => ({ write, calculate, import: importData, recalculate, quota, quotaReview, companyWrite, companyCalculate, catalog })[operation] }
  }, [signature])
  // 账号或权限变化时重建页面内的表单，旧弹窗和选人结果不带入下一账号。
  return <Context.Provider key={signature} value={access}>{children}</Context.Provider>
}

export function useAttendanceAccess() { return useContext(Context) }

export function AttendanceWriteButton({ operation = 'write', onClick, ...props }: ButtonProps & { operation?: Operation }) {
  const access = useAttendanceAccess()
  const current = useRef(access); current.current = access
  if (!access.can(operation)) return null
  return <Button {...props} onClick={event => { if (current.current.can(operation)) onClick?.(event) }} />
}

export function AttendanceWriteModal({ operation = 'write', open, onOk, ...props }: ModalProps & { operation?: Operation }) {
  const access = useAttendanceAccess()
  const current = useRef(access); current.current = access
  return <Modal {...props} open={!!open && access.can(operation)} onOk={event => { if (current.current.can(operation)) onOk?.(event) }} />
}

export function useAttendanceConfirm() {
  const { modal } = App.useApp()
  const access = useAttendanceAccess()
  const current = useRef(access); current.current = access
  const handles = useRef(new Set<{ destroy: () => void }>())
  useEffect(() => () => { handles.current.forEach(handle => handle.destroy()); handles.current.clear() }, [])
  return {
    confirm: (config: ModalFuncProps, operation: Operation = 'write') => {
      if (!current.current.can(operation)) return
      const handle = modal.confirm({ ...config, onOk: () => { if (current.current.can(operation)) return config.onOk?.() } })
      handles.current.add(handle)
      return handle
    },
  }
}
