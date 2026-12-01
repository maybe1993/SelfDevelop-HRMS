import { useEffect, useState } from 'react'
import { Alert, Button, Modal, Table } from 'antd'
import { schedulingApi, type CompCredit } from '../api/scheduling'

export function CompCreditHistory({id, label, close}:{id:number; label:string; close:()=>void}) {
  const [rows,setRows] = useState<CompCredit[]>()
  const [error,setError] = useState('')
  const [attempt,setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setRows(undefined); setError('')
    schedulingApi.overtimeCredits(id).then(result => {
      if (!Array.isArray(result.items)) throw new Error('转入记录未读完整，请重试。')
      if (current) setRows(result.items)
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '暂时无法读取转入记录。') })
    return () => { current = false }
  }, [id, attempt])
  return <Modal title={label+' · 加班转入记录'} open onCancel={close} footer={null} width={800}>
    {error ? <Alert type="warning" message={error} action={<Button onClick={()=>setAttempt(n=>n+1)}>重试</Button>}/> :
      <Table rowKey="id" size="small" loading={!rows} dataSource={rows} pagination={{pageSize:10}}
        locale={{emptyText:'没有加班转入记录'}} columns={[
          {title:'加班日期',dataIndex:'work_date'}, {title:'有效加班（分钟）',dataIndex:'effective_minutes'},
          {title:'适用规则',render:(_,r)=>r.rule_name ? r.rule_name + '（第 '+r.rule_version+' 版）' : '待核对'},
          {title:'调休比例',dataIndex:'compensatory_ratio'},
          {title:'最后可用日期',render:(_,r)=>r.expires_on === undefined ? '待核对' : r.expires_on ?? '长期有效'},
          {title:'本次增减（分钟）',dataIndex:'changed_minutes'}, {title:'该日已转入（分钟）',dataIndex:'credited_minutes'},
        ]}/>}
  </Modal>
}
