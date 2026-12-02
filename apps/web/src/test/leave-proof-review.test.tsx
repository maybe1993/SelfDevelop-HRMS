import { App } from 'antd'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { portalApi, type TodoItem } from '../api/portal'
import { ApprovalContent } from '../components/ApprovalContent'
import { LeaveRequestProof } from '../components/LeaveRequestProof'

configure({ asyncUtilTimeout: 15000 })

const proof = {id:'01010101-3311-4411-8811-000000000003',filename:'合成证明.pdf',media_type:'application/pdf',size_bytes:5}
const detail = {instance_id:10,business_type:'leave',form:{start_date:'2027-03-01',end_date:'2027-03-02',proof_id:proof.id},
  status:'rejected',nodes:[],timeline:[],require_proof:true}
const action=()=>screen.getByRole('button',{name:'重新提交请假申请'})
function show(edit=true) { return render(<App><LeaveRequestProof id={10} edit={edit} saved={()=>{}} close={()=>{}}/></App>) }
afterEach(()=>{ cleanup();vi.restoreAllMocks();vi.unstubAllGlobals() })

it('当前审批人按返回的查看许可下载，原表单中的文件编号始终隐藏',async()=>{
  const item:TodoItem={node_id:11,instance_id:10,business_type:'leave',node_name:'主管',applicant_id:1,form:detail.form,submitted_at:null}
  const read=vi.spyOn(api,'download').mockResolvedValue({blob:new Blob(['12345']),contentType:'application/pdf',disposition:'attachment'})
  const url=vi.fn(()=> 'blob:proof')
  vi.stubGlobal('URL',class extends URL { static createObjectURL=url;static revokeObjectURL=vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(()=>{})
  const r=render(<ApprovalContent item={{...item, proof:null}}/>)
  expect(screen.queryByText(proof.id)).not.toBeInTheDocument()
  expect(screen.queryByRole('button',{name:/下载请假证明/})).not.toBeInTheDocument()
  r.rerender(<ApprovalContent item={{...item,proof}}/>)
  fireEvent.click(screen.getByRole('button',{name:/下载请假证明/}))
  await waitFor(()=>expect(url).toHaveBeenCalled())
  expect(read).toHaveBeenCalledWith('/v1/leave-proofs/'+proof.id+'/download')
  r.unmount()
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:proof')
})

it.each(['沿用','更换','补传'])('本人被驳回后%s证明再重提',async mode=>{
  vi.spyOn(portalApi,'requestDetail').mockResolvedValue({...detail,proof:mode==='补传'?null:proof})
  const posted=vi.spyOn(portalApi,'resubmitRequest').mockResolvedValue({instance_id:10,status:'pending',message:'已提交'})
  const fresh={...proof,id:'01010101-3311-4411-8811-000000000004',filename:'新证明.jpg',media_type:'image/jpeg'}
  const upload=vi.spyOn(api,'upload').mockResolvedValue(fresh)
  show()
  await screen.findByText(/2027-03-01 至 2027-03-02/)
  if (mode==='沿用') {
    expect(screen.getByRole('button',{name:/下载请假证明/})).toBeInTheDocument()
    fireEvent.click(action())
    await waitFor(()=>expect(posted).toHaveBeenCalledWith(10,undefined))
    expect(upload).not.toHaveBeenCalled()
    return
  }
  if (mode==='更换') fireEvent.click(screen.getByRole('button',{name:'更换请假证明'}))
  expect(action()).toBeDisabled()
  await screen.findByText('请先上传这次请假的证明。')
  expect(posted).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('选择请假证明'),{target:{files:[new File(['12345'],fresh.filename,{type:fresh.media_type})]}})
  expect(upload).not.toHaveBeenCalled()
  expect(action()).toBeDisabled()
  fireEvent.click(screen.getByRole('button',{name:'确认上传〔'+fresh.filename+'〕'}))
  await screen.findByText('已上传：新证明.jpg')
  await waitFor(()=>expect(action()).toBeEnabled())
  fireEvent.click(action())
  await waitFor(()=>expect(posted).toHaveBeenCalledWith(10,{proof_id:fresh.id}))
})

it('审批人切到另一份原件时能立即下载，之前延迟返回的文件不会弹出', async () => {
  const item:TodoItem={node_id:11,instance_id:10,business_type:'leave',node_name:'主管',applicant_id:1,form:detail.form,submitted_at:null}
  const doc={blob:new Blob(['12345']),contentType:'application/pdf',disposition:'attachment'}
  let finish!: (reply:typeof doc)=>void
  const read=vi.spyOn(api,'download').mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve})).mockResolvedValueOnce(doc)
  const url=vi.fn(()=> 'blob:second-doc')
  vi.stubGlobal('URL',class extends URL { static createObjectURL=url;static revokeObjectURL=vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(()=>{})
  const r=render(<ApprovalContent item={{...item,proof}}/>)
  fireEvent.click(screen.getByRole('button',{name:/下载请假证明/}))
  await waitFor(()=>expect(read).toHaveBeenCalledTimes(1))
  const second={...proof,id:'01010101-3311-4411-8811-000000000088',filename:'第二份证明.pdf'}
  r.rerender(<ApprovalContent item={{...item,proof:second}}/>)
  fireEvent.click(screen.getByRole('button',{name:/第二份证明.pdf/}))
  await waitFor(()=>expect(url).toHaveBeenCalledTimes(1))
  expect(read).toHaveBeenLastCalledWith('/v1/leave-proofs/'+second.id+'/download')
  await act(async()=>finish(doc))
  expect(url).toHaveBeenCalledTimes(1)
})

it('提交人被驳回后可改时段，用原证明重新提交', async () => {
  vi.spyOn(portalApi,'requestDetail').mockResolvedValue({...detail,proof})
  const posted=vi.spyOn(portalApi,'resubmitRequest').mockResolvedValue({instance_id:10,status:'pending',message:'已提交'})
  show()
  fireEvent.click(await screen.findByRole('button',{name:'修改请假时段'}))
  fireEvent.change(screen.getByLabelText('开始时间'),{target:{value:'09:30'}})
  fireEvent.change(screen.getByLabelText('结束日期'),{target:{value:'2027-03-03'}})
  fireEvent.click(action())
  await waitFor(()=>expect(posted).toHaveBeenCalledWith(10,{
    start_date:'2027-03-01', start_time:'09:30', end_date:'2027-03-03', end_time:'24:00',
  }))
})
