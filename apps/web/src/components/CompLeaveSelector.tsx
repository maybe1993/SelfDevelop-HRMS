import { LeaveProofField } from './LeaveProofFields'
import { useEffect, useState } from 'react'
import { Alert, Button, Card, Descriptions, Form, Input, Spin } from 'antd'
import { portalApi, type CompLeaveInfo } from '../api/portal'

function useCompLeave(onDate?: string) {
  const [data, setData] = useState<{key:string; day:string; item:CompLeaveInfo}>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setData(undefined); setError('')
    portalApi.compLeaveTypes(onDate).then(result => {
      if (!current) return
      const [item] = Array.isArray(result.items) ? result.items : []
      if (!Array.isArray(result.items) || result.items.length !== 1 || !item?.key || !item.name || !result.on_date || (onDate && result.on_date !== onDate)) {
        throw new Error('当前无法确认这一天适用的调休假别，请联系人事核对。')
      }
      setData({key:onDate ?? '', day:result.on_date, item})
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '调休资料暂时读取失败。') })
    return () => { current = false }
  }, [onDate, attempt])
  return {data:data?.key === (onDate ?? '') ? data : undefined,error,retry:()=>setAttempt(n=>n+1)}
}

function Balance({state}:{state:ReturnType<typeof useCompLeave>}) {
  if (state.error) return <Alert type="warning" showIcon message={state.error} action={<Button onClick={state.retry}>重新读取</Button>}/>
  if (!state.data) return <Spin/>
  const {item, day} = state.data
  const unit = item.balance_unit === 'hour' ? '小时' : item.balance_unit === 'day' ? '天' : null
  const amount = (n: string | number | null | undefined) => n == null || !unit ? '待核对' : n + ' ' + unit
  return <Descriptions size="small" column={1} items={[
    {key:'type',label:'调休假别',children:item.name},
    {key:'balance',label:day+' 可用余额（含历年未到期部分）',children:amount(item.remaining_amount)},
    {key:'step',label:'最小计算步长',children:amount(item.balance_step)},
    {key:'overdraft',label:'透支设置',children:item.allow_overdraft === true ? '允许透支上限 '+amount(item.overdraft_limit) : item.allow_overdraft === false ? '不允许透支' : '待核对'},
  ]}/>
}
export function MyCompLeaveBalance() {
  const state = useCompLeave()
  return <Card title="我的调休余额" size="small"><Balance state={state}/></Card>
}
export function CompLeaveSelector() {
  const form = Form.useFormInstance()
  const selectedDay = Form.useWatch('leave_start', form) as string | undefined
  const state = useCompLeave(selectedDay || undefined)
  const selectedKey = state.data?.item.key
  const [proofKind,setProofKind] = useState<string>()
  useEffect(() => {
    if (state.data) setProofKind(state.data.item.require_proof ? state.data.item.key : undefined)
  }, [state.data])
  const proofKey = state.data ? (state.data.item.require_proof ? state.data.item.key : undefined) : proofKind
  useEffect(() => { form.setFieldValue('comp_leave_type', selectedKey) }, [form, selectedKey])
  return <>
    <Form.Item name="comp_leave_type" hidden preserve={false} rules={[{ validator: (_,value) =>
      selectedKey && value === selectedKey ? Promise.resolve() : Promise.reject(new Error('请先核对开始日期的有效调休假别')) }]}><Input /></Form.Item>
    <Balance state={state}/>
    {proofKey && <LeaveProofField key={proofKey} />}
    <p>填写实际调休的起止日期和时间。申请提交后预留额度，批准后记为已用，驳回或撤回后释放。</p>
  </>
}
