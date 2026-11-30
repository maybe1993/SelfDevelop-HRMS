import { useCallback, useLayoutEffect, useRef } from 'react'

// 账号或权限切换会卸载旧页面；异步核对结束后，旧页面不能再发起保存。
export function useCurrentPage() {
  const alive = useRef(true)
  useLayoutEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  return useCallback(() => alive.current, [])
}
