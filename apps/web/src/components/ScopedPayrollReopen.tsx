import { useEffect, useState } from 'react'
import { Alert, Button, List, Modal, Space, Spin } from 'antd'
import { ApiError } from '../api/client'
import { payrollReopenApi, type PayrollReopenEmployee } from '../api/payroll-reopen'
import { PayrollReopenReview } from './PayrollReopenReview'

export function ScopedPayrollReopen({ taskId, period }: { taskId: number; period: string }) {
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState<PayrollReopenEmployee | null>(null)
  const [page, setPage] = useState(1)
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<Awaited<ReturnType<typeof payrollReopenApi.listEmployees>> | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open || selected) return
    let current = true
    payrollReopenApi.listEmployees(taskId, page).then(response => {
      if (current) setResult(response)
    }).catch(e => {
      if (!current) return
      setError(e instanceof ApiError && [403, 404].includes(e.status)
        ? '当前账号没有可办理的原锁定工资。'
        : '暂时无法读取可办理员工，请重试。')
    })
    return () => { current = false }
  }, [open, selected, taskId, page, attempt])

  function load(show: boolean, next: number) {
    setOpen(show)
    setSelected(null)
    setPage(next)
    setResult(null)
    setError('')
    setAttempt(value => value + 1)
  }

  return <>
    <Button type="link" size="small" onClick={() => load(true, 1)}>按人办理工资重开</Button>
    {open && (selected
      ? <PayrollReopenReview key={selected.detail_id} taskId={taskId} employeeId={selected.employee_id}
        detailId={selected.detail_id} period={period} title={`${period} ${selected.employee_name}（${selected.employee_no}）工资重开`}
        close={() => load(true, page)} />
      : <Modal title={`${period} 选择办理员工`} open onCancel={() => load(false, 1)} footer={null} width={520}>
        {!result && !error && <Spin aria-label="正在读取可办理员工" />}
        {error && <Space direction="vertical">
          <Alert type="error" message={error} showIcon />
          <Button onClick={() => load(true, page)}>重新读取员工</Button>
        </Space>}
        {result && <>
          <List dataSource={result.items} rowKey="detail_id" locale={{ emptyText: '当前没有可办理的原锁定工资。' }}
            renderItem={employee => <List.Item>
              <Button type="link" onClick={() => { setResult(null); setSelected(employee) }}>
                {`${employee.employee_name}（${employee.employee_no}）`}
              </Button>
            </List.Item>} />
          {(page > 1 || page * result.page_size < result.total) && <Space wrap>
            <Button disabled={page === 1} onClick={() => load(true, page - 1)}>上一页</Button>
            <span>第 {page} 页</span>
            <Button disabled={page * result.page_size >= result.total} onClick={() => load(true, page + 1)}>下一页</Button>
          </Space>}
        </>}
      </Modal>)}
  </>
}
