import { createContext, useContext, useEffect, useMemo, useRef, type PropsWithChildren } from 'react'
import { App, Button, Modal, type ButtonProps, type ModalProps, type ModalFuncProps } from 'antd'
import type { CurrentUser } from '../api/client'

import { accessSignature, canAccess } from '../utils/role-access'

type Operation = 'write' | 'calculate' | 'import' | 'recalculate' | 'quota' | 'quotaReview' | 'companyWrite' | 'companyCalculate' | 'catalog' | 'overtimeManage' | 'companyOvertimeManage' | 'companyOvertimeCalculate' | 'companyScheduleApprovalManage'
type Access = { can: (operation: Operation) => boolean }
const Context = createContext<Access>({ can: () => false })

export function AttendanceAccessProvider({ user, children }: PropsWithChildren<{ user?: CurrentUser | null }>) {
  const signature = accessSignature(user)
  const access = useMemo(() => {
    const admin = user?.is_super === true
    const company = user?.data_scope_unrestricted === true
    const write = canAccess(user, 'attendance:write')
    const overtimeManage = canAccess(user, 'attendance:overtime_rule_manage')
    const companyOvertimeManage = overtimeManage && (admin || company)
    const companyOvertimeCalculate = companyOvertimeManage && canAccess(user, 'attendance:calculate')
    const calculate = write && canAccess(user, 'attendance:calculate')
    const importData = canAccess(user, 'attendance:import')
    const recalculate = canAccess(user, 'attendance:calculate')
    const quota = canAccess(user, 'leave:write')
    const quotaReview = quota && canAccess(user, 'leave:read')
    const companyWrite = write && (admin || company)
    const companyCalculate = calculate && (admin || company)
    const companyScheduleApprovalManage = companyWrite && canAccess(user, 'attendance:schedule_approval_manage')
    const catalog = canAccess(user, 'attendance:read') || canAccess(user, 'portal:access')
    return { can: (operation: Operation) => ({ write, calculate, import: importData, recalculate, quota, quotaReview, companyWrite, companyCalculate, catalog, overtimeManage, companyOvertimeManage, companyOvertimeCalculate, companyScheduleApprovalManage })[operation] }
  }, [signature, user])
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
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => {
    alive.current = false; handles.current.forEach(handle => handle.destroy()); handles.current.clear()
  } }, [])
  return {
    confirm: (config: ModalFuncProps, operation: Operation = 'write') => {
      if (!alive.current || !current.current.can(operation)) return
      const handle = modal.confirm({ ...config, onOk: () => { if (alive.current && current.current.can(operation)) return config.onOk?.() } })
      handles.current.add(handle)
      return handle
    },
  }
}
