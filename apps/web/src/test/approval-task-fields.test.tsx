import { App } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { portalApi, type TodoItem } from '../api/portal'
import { ApprovalTaskActions } from '../components/ApprovalTaskActions'

const item: TodoItem = { node_id: 3, instance_id: 2, business_type: 'leave', node_name: '补充资料', node_type: 'fill', can_reject_to_applicant:true,
  applicant_id: 4, submitted_at: null, can_act: true, form: { start_date: '2026-12-01', days: '1' },
  field_access: { note: { mode:'editable', required:true }, start_date: { mode:'readonly', required:true },
    days: {mode:'readonly',required:false} }, reject_strategy: 'to_previous' }
afterEach(() => { cleanup(); vi.restoreAllMocks() })

async function visibleDialog() {
  const dialog = await screen.findByRole('dialog')
  await waitFor(() => expect(dialog).toBeVisible(), {timeout:15000})
  return within(dialog)
}

it('填写步骤只送出实际修改的内容，请假日期和天数保持只读', async () => {
  const act = vi.spyOn(portalApi,'actTodo').mockResolvedValue({ message:'已提交填写' } as never)
  const saved = vi.fn()
  render(<App><ApprovalTaskActions item={{...item,form:{...item.form,note:'提交人原说明'}}} saved={saved}/></App>)
  fireEvent.click(screen.getByRole('button',{name:'填写资料'}))
  const dialog = await visibleDialog()
  const submit = dialog.getByRole('button',{name:'提交填写'})
  expect(submit).toBeDisabled()
  expect(dialog.getByRole('textbox',{name:'本次补充说明'})).toHaveValue('')
  await waitFor(() => expect(dialog.getByText('2026-12-01')).toBeVisible(), {timeout:15000})
  expect(dialog.queryByRole('textbox',{name:'开始日期'})).not.toBeInTheDocument()
  fireEvent.change(dialog.getByRole('textbox',{name:'本次补充说明'}),{target:{value:'原申请已核对'}})
  fireEvent.click(submit)
  await waitFor(() => expect(saved).toHaveBeenCalledTimes(1))
  expect(act).toHaveBeenCalledWith(3,{action:'approve',comment:undefined,field_updates:{note:'原申请已核对'}})
})
it('只读必填缺值时暂停通过，驳回给提交人与退回上一步分开', async () => {
  const act = vi.spyOn(portalApi,'actTodo').mockResolvedValue({message:'已驳回给提交人'} as never)
  render(<App><ApprovalTaskActions item={{...item,form:{note:'资料错误'},field_access:{start_date:{mode:'readonly',required:true}}}} saved={vi.fn()}/></App>)
  fireEvent.click(screen.getByRole('button',{name:'填写资料'}))
  let dialog = await visibleDialog()
  expect(dialog.getByRole('button',{name:'提交填写'})).toBeDisabled()
  await waitFor(() => expect(dialog.getByText(/是只读必填项/)).toBeVisible(), {timeout:15000})
  fireEvent.click(dialog.getByRole('button',{name:/返\s*回/}))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByRole('button',{name:'退回上一步'})).toBeVisible()
  fireEvent.click(screen.getByRole('button',{name:'驳回给提交人'}))
  dialog=await visibleDialog()
  const reject=dialog.getByRole('button',{name:'驳回给提交人'})
  expect(reject).toBeDisabled()
  fireEvent.change(dialog.getByLabelText('驳回原因'),{target:{value:'请调整请假日期'}})
  fireEvent.click(reject)
  await waitFor(()=>expect(act).toHaveBeenCalledWith(3,{action:'reject_to_applicant',comment:'请调整请假日期'}))
})
it('角色仅能查看时禁改，零及否都算已填写，旧步骤不提交额外字段', async () => {
  const act = vi.spyOn(portalApi,'actTodo').mockResolvedValue({message:'已通过'} as never)
  const row: TodoItem = {...item,node_type:'approval',business_type:'contract',form:{probation_months:0, correct_existing:false},
    field_access:{probation_months:{mode:'readonly',required:true},correct_existing:{mode:'readonly',required:true}}}
  render(<App><ApprovalTaskActions item={row} saved={vi.fn()}/></App>)
  fireEvent.click(screen.getByRole('button',{name:/通\s*过/}))
  const dialog=await visibleDialog()
  const submit = dialog.getByRole('button',{name:/通\s*过/})
  expect(submit).toBeEnabled()
  fireEvent.click(submit)
  await waitFor(()=>expect(act).toHaveBeenCalledWith(3,{action:'approve',comment:undefined}))
})

it('调班被工时上限拦截时保留办理窗口，再试成功时显示工时提醒', async () => {
  const rejected = '排班已超过方案上限。本次修改未保存，请联系考勤管理员核对排班。'
  const notice = '调班已批准，员工可以查看新班次。工时提醒：本周已排 13.00 小时，超过 12.00 小时的上限。'
  const act = vi.spyOn(portalApi, 'actTodo')
    .mockRejectedValueOnce(new Error(rejected))
    .mockResolvedValueOnce({ message: notice } as never)
  const saved = vi.fn()
  const row: TodoItem = { ...item, node_type: 'approval', business_type: 'schedule_change',
    form: { work_date: '2026-12-07', old_shift_name: '白班', new_shift_name: '短班' },
    field_access: { work_date: { mode: 'readonly', required: true } } }
  render(<App><ApprovalTaskActions item={row} saved={saved} /></App>)
  fireEvent.click(screen.getByRole('button', { name: /通\s*过/ }))
  const dialog = await visibleDialog()
  fireEvent.click(dialog.getByRole('button', { name: /通\s*过/ }))
  expect(await dialog.findByText(rejected)).toBeVisible()
  expect(saved).not.toHaveBeenCalled()
  fireEvent.click(dialog.getByRole('button', { name: /通\s*过/ }))
  expect(await screen.findByText(notice)).toBeVisible()
  expect(act).toHaveBeenCalledTimes(2)
  expect(saved).toHaveBeenCalledTimes(1)
})

it('旧配置即使把调薪金额标成可编辑，办理人仍只能补充说明', async () => {
  const act=vi.spyOn(portalApi,'actTodo').mockResolvedValue({message:'已记录'} as never)
  const row: TodoItem = {...item,node_type:'approval',business_type:'salary_adjust',
    form:{new_amount:'8000', note:'提交人申请调薪'},
    field_access:{new_amount:{mode:'editable',required:true},note:{mode:'editable',required:true}}}
  render(<App><ApprovalTaskActions item={row} saved={vi.fn()}/></App>)
  fireEvent.click(screen.getByRole('button',{name:/通\s*过/}))
  const dialog=await visibleDialog()
  await waitFor(() => expect(dialog.getByText('8000')).toBeVisible(), {timeout:15000})
  expect(dialog.queryByRole('spinbutton')).not.toBeInTheDocument()
  await waitFor(() => expect(dialog.getByText(/提交人申请调薪/)).toBeVisible(), {timeout:15000})
  const submit=dialog.getByRole('button',{name:/通\s*过/})
  expect(submit).toBeDisabled()
  fireEvent.change(dialog.getByLabelText('本次补充说明'),{target:{value:'已核对申请依据'}})
  fireEvent.click(submit)
  await waitFor(()=>expect(act).toHaveBeenCalledWith(3,{action:'approve',comment:undefined,field_updates:{note:'已核对申请依据'}}))
})

it('只能确认已交证明的人员可办理必填项，页面不提供原件', async () => {
  render(<App><ApprovalTaskActions item={{...item,proof_submitted:true,proof:null,
    field_access:{proof_id:{mode:'readonly',required:true}}}} saved={vi.fn()}/></App>)
  fireEvent.click(screen.getByRole('button',{name:'填写资料'}))
  const dialog=await visibleDialog()
  await waitFor(() => expect(dialog.getByText('已提交')).toBeVisible(), {timeout:15000})
  expect(dialog.queryByRole('button',{name:/下载/})).not.toBeInTheDocument()
  expect(dialog.getByRole('button',{name:'提交填写'})).toBeEnabled()
})

it('或签可以只投不同意票，也能将填错的整份申请驳回给提交人', async () => {
  const act = vi.spyOn(portalApi, 'actTodo').mockResolvedValue({message:'已记录'} as never)
  const row: TodoItem = {...item, node_type:'approval', need_all_or:'any', group_pending:2, reject_strategy:'to_applicant'}
  render(<App><ApprovalTaskActions item={row} saved={vi.fn()}/></App>)
  expect(screen.getByRole('button', {name:'驳回给提交人'})).toBeVisible()
  fireEvent.click(screen.getByRole('button', {name:'本步不同意'}))
  const dialog = await visibleDialog()
  fireEvent.click(dialog.getByRole('button', {name:'确认投票'}))
  await waitFor(() => expect(act).toHaveBeenCalledWith(3, {action:'reject', comment:undefined}))
})
