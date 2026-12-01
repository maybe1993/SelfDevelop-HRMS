import { useEffect, useState } from 'react'
import { Alert, Button, Modal, Table } from 'antd'
import { schedulingApi, type CreditHistory } from '../api/scheduling'

export function CompCreditHistory({ id, label, close }: { id: number; label: string; close: () => void }) {
  const [history, setHistory] = useState<CreditHistory>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setHistory(undefined)
    setError('')
    schedulingApi.overtimeCredits(id).then(result => {
      if (!Array.isArray(result.items)) throw new Error('转入记录未读完整，请重试。')
      if (current) setHistory(result)
    }).catch(e => {
      if (current) setError(e instanceof Error ? e.message : '暂时无法读取转入记录。')
    })
    return () => { current = false }
  }, [id, attempt])

  return (
    <Modal title={label + ' · 加班转入记录'} open onCancel={close} footer={null} width={960}>
      {error ? (
        <Alert type="warning" message={error} action={<Button onClick={() => setAttempt(n => n + 1)}>重试</Button>} />
      ) : (
        <>
          {history?.on_date && (
            <p>截至 {history.on_date}，{history.expired_unused_minutes == null
              ? '该年度过期未休的分钟数待核对'
              : '该年度共有 ' + history.expired_unused_minutes + ' 分钟已过期未休'}。最后可用日期当天仍可使用。</p>
          )}
          <Table rowKey="id" size="small" loading={!history} dataSource={history?.items} pagination={{ pageSize: 10 }}
            scroll={{ x: 850 }} locale={{ emptyText: '没有加班转入记录' }} columns={[
              { title: '加班日期', dataIndex: 'work_date' },
              { title: '有效加班（分钟）', dataIndex: 'effective_minutes' },
              { title: '适用规则', render: (_, row) => row.rule_name && row.rule_version != null
                ? row.rule_name + '（第 ' + row.rule_version + ' 版）' : row.rule_name || '待核对' },
              { title: '调休比例', dataIndex: 'compensatory_ratio' },
              { title: '最后可用日期', render: (_, row) => row.expires_on === undefined ? '待核对' : row.expires_on ?? '长期有效' },
              { title: '过期未休（分钟）', render: (_, row) => row.expired_unused_minutes ?? '待核对' },
              { title: '本次增减（分钟）', dataIndex: 'changed_minutes' },
              { title: '该日已转入（分钟）', dataIndex: 'credited_minutes' },
            ]} />
        </>
      )}
    </Modal>
  )
}
