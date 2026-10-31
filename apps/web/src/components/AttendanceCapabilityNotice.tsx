import { useEffect, useState } from 'react'
import { Alert, Button } from 'antd'
import { api } from '../api/client'

type Capability = { key: string; name: string; status: 'partial' | 'storage_only'; label: string; detail: string }

export function AttendanceCapabilityNotice({ capabilityKey }: { capabilityKey: string }) {
  const [items, setItems] = useState<Capability[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setItems(null); setFailed(false)
    void api.get<{ version: number; items: Capability[] }>('/v1/attendance/settings/capabilities').then(data => {
      if (data.version !== 1 || !Array.isArray(data.items) || data.items.some(x => !x ||
        typeof x.key !== 'string' || typeof x.name !== 'string' || typeof x.label !== 'string' ||
        typeof x.detail !== 'string' || !['partial', 'storage_only'].includes(x.status))) throw new Error('invalid capability response')
      if (current) setItems(data.items)
    }).catch(() => { if (current) setFailed(true) })
    return () => { current = false }
  }, [attempt])
  const item = items?.find(x => x.key === capabilityKey)
  if (failed || (items && !item)) return <Alert style={{ marginBottom: 16 }} type="warning" showIcon
    message="暂时无法确认这项设置的使用情况"
    description="请重试查看说明；保存成功不能作为已参与计算的依据。"
    action={<Button size="small" onClick={() => setAttempt(x => x + 1)}>重新读取</Button>} />
  if (!item) return <Alert style={{ marginBottom: 16 }} type="info" showIcon
    message="正在核对这项设置的使用情况" />
  return <Alert style={{ marginBottom: 16 }} type={item.status === 'storage_only' ? 'warning' : 'info'} showIcon
    message={`${item.name}：${item.label}`} description={item.detail} />
}
