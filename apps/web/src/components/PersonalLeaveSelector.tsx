import { LeaveProofField } from './LeaveProofFields'
import { useEffect, useState } from 'react'
import { Alert, Button, Form, Select } from 'antd'
import { portalApi, type PersonalLeaveType } from '../api/portal'

export function PersonalLeaveSelector() {
  const form=Form.useFormInstance()
  const selectedDay=Form.useWatch('leave_start',form) as string | undefined
  const selected=Form.useWatch('leave_type',form) as string | undefined
  const [data,setData]=useState<{forDate:string; onDate:string; items:PersonalLeaveType[]; note:string|null}>()
  const [error,setError]=useState('')
  const [attempt,setAttempt]=useState(0)
  const [proofKind,setProofKind]=useState<string>()
  useEffect(()=>{
    let current=true
    setData(undefined); setError('')
    portalApi.leaveTypes(selectedDay || undefined).then(result=>{
      if(!current) return
      if (!result.on_date || (selectedDay && result.on_date !== selectedDay) || !Array.isArray(result.items))
        throw new Error('所选日期的假别资料未读完整，请重试。')
      setData({forDate:selectedDay??'',onDate:result.on_date,items:result.items,note:result.note})
      const key = form.getFieldValue('leave_type')
      if(key && !result.items.some(v=>v.key===key)) form.setFieldValue('leave_type',undefined)
    }).catch(e=>{if(current)setError(e instanceof Error?e.message:'可申请假别暂时读取失败。')})
    return ()=>{current=false}
  },[selectedDay,attempt,form])
  const list=data?.forDate===(selectedDay??'') ? data : undefined
  const active=list?.items.find(v=>v.key===selected)
  useEffect(() => {
    if (!selected || list) setProofKind(active?.require_proof ? active.key : undefined)
  }, [selected, list, active])
  const showProof = !!selected && (list ? active?.require_proof : proofKind === selected)
  useEffect(()=>{form.setFieldValue('catalog_kind',active?.special_kind)},[active?.special_kind,form])
  const unit=active?.balance_unit==='hour'?'小时':'天'
  let balance:string|undefined
  if(active && list){
    const period=active.special_kind==='compensatory' ? list.onDate+' 可用调休余额（含历年未到期部分）' : list.onDate.slice(0,4)+' 年度可用余额'
    if(active.balance_state==='available' && active.remaining_amount!=null)balance=period+'：'+active.remaining_amount+' '+unit
    else if(active.balance_state==='unlimited')balance='该假别不按额度扣减。'
    else if(active.balance_state==='not_granted')balance='该年度还没有可用额度，请联系人事核对。'
    else balance='余额需要人事核对后才能申请。'
  }
  return <>
    <Form.Item name="leave_type" label="假别" preserve={false} rules={[{required:true,message:'请选择要申请的假别'},
      {validator:(_,value)=>{
        if(!value) return Promise.resolve()
        const found=list?.items.find(v=>v.key===value)
        return found && ['available','unlimited'].includes(found.balance_state) ? Promise.resolve() : Promise.reject(new Error('请先核对所选日期的假别和额度。'))
      }}]}>
      <Select showSearch optionFilterProp="label" loading={!list&&!error} placeholder="选择可申请的假别"
        options={list?.items.map(v=>({value:v.key,label:v.name}))}/>
    </Form.Item>
    {showProof && <LeaveProofField key={selected} />}
    {error && <Alert type="warning" showIcon message={error} action={<Button onClick={()=>setAttempt(x=>x+1)}>重新读取</Button>}/>}
    {list && !list.items.length && <Alert type="info" message="当前没有可自助申请的假别，请联系人事核对。"/>}
    {list?.note && <p>{list.note}</p>}
    {active && <><p>{balance}</p><p>{active.balance_step == null ? '' : '最小计算步长：'+active.balance_step+' '+unit+'。'}
      {active.allow_overdraft ? '允许透支上限：'+active.overdraft_limit+' '+unit+'。' : '余额不足时不允许透支。'}</p></>}
  </>
}
