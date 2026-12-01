import { useEffect, useState } from 'react'
import { Alert, Button, Card, Space, Spin } from 'antd'
import { useRoleAccess } from './RoleAccess'
import { hrApi } from '../api/hr'
import { contractActions, ContractTerms } from './ContractRequestFields'

const localTime = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false })

export function ContractHistory({ contractId }: { contractId: number }) {
  const canViewRemark = useRoleAccess().canView('employee:view_other_sensitive', 'personnel')
  const [page, setPage] = useState(1)
  const [attempt, setAttempt] = useState(0)
  const [data, setData] = useState<Awaited<ReturnType<typeof hrApi.contractHistory>>>()
  const [error, setError] = useState('')
  useEffect(() => {
    let current = true
    setData(undefined); setError('')
    hrApi.contractHistory(contractId, page).then(result => {
      if (!Array.isArray(result.items) || result.page !== page || result.page_size !== 20 || !Number.isSafeInteger(result.total) || result.total < 0) {
        throw new Error('暂时无法读取完整的办理记录，请重试。')
      }
      if (!current) return
      const last = Math.max(1, Math.ceil(result.total / 20))
      if (page > last) setPage(last)
      else setData(result)
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '暂时无法查询办理记录。') })
    return () => { current = false }
  }, [contractId, page, attempt])
  return <Card size="small" title="办理记录" style={{ marginTop: 16 }}>
    {error ? <Alert type="warning" message={error} action={<Button onClick={() => setAttempt(n => n + 1)}>重试</Button>} /> :
      !data || data.page !== page ? <Spin /> : <Space direction="vertical" style={{ width: '100%' }}>
        {data.items.length === 0 && <p>这份合同暂无办理记录。</p>}
        {data.items.map((event, index) => {
          const time = Date.parse(event.created_at)
          const source = event.source === 'approval' ? '审批通过后办理' : event.source === 'manual' ? 'HR 直接办理' : '来源待核对'
          return <Card key={index} size="small" title={contractActions[event.operation] ?? '其他合同事项'}>
            <p>{Number.isNaN(time) ? '办理时间待核对' : localTime.format(time)} · {source}</p>
            {event.before_terms && <ContractTerms title="办理前合同" value={event.before_terms} hideRemark={!canViewRemark} />}
            {event.after_terms && <ContractTerms title="办理后合同" value={event.after_terms} hideRemark={!canViewRemark} />}
          </Card>
        })}
        {data.total > data.page_size && <Space>
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>上一页记录</Button>
          <span>第 {page} 页，共 {Math.ceil(data.total / data.page_size)} 页</span>
          <Button disabled={page * data.page_size >= data.total} onClick={() => setPage(page + 1)}>下一页记录</Button>
        </Space>}
      </Space>}
  </Card>
}
