import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import { FlowInbox } from '../components/FlowInbox'
import { api } from '../api/client'
import { editedNode } from '../utils/flow-designer-form'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
const reminder = { id: 12, kind: 'notice', business_type: 'leave', is_read: false, received_at: '2026-12-02T00:00:00Z' }
const copy = { ...reminder, id: 9, kind: 'copy', is_read: true }

it('员工查看办理提醒和抄送，可翻到更早的收件', async () => {
  const get = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.endsWith('/12')) return { ...reminder, fields: [] }
    if (path.endsWith('/9')) return { ...copy, fields: [{ key: 'salary_kind', label: '工资类型', value: 'monthly' }] }
    return path.includes('before_id') ? { rows: [copy], next_before_id: null } : { rows: [reminder], next_before_id: 12 }
  })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ is_read: true })
  render(<FlowInbox />)
  fireEvent.click(await screen.findByRole('button', { name: /^查\s*看$/ }))
  await waitFor(() => expect(screen.getByText(/请假申请已到通知步骤/)).toBeVisible(), { timeout: 15000 })
  await waitFor(() => expect(post).toHaveBeenCalledWith('/v1/my/flow-inbox/12/read'))
  fireEvent.click(screen.getByRole('button', { name: /^关\s*闭$/ }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), { timeout: 15000 })
  fireEvent.click(screen.getByRole('button', { name: '查看更早的记录' }))
  await waitFor(() => expect(screen.getAllByRole('button', { name: /^查\s*看$/ })).toHaveLength(2))
  fireEvent.click(screen.getAllByRole('button', { name: /^查\s*看$/ })[1])
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByText('月薪')).toBeVisible(), { timeout: 15000 })
  expect(get).toHaveBeenCalledWith('/v1/my/flow-inbox?before_id=12')
})
it('通知步骤保存选中的收件人', () => {
  const step = editedNode({ type: 'notify', name: '通知人事', approver_user: [11, 12] }, null)
  expect(step.approver_rule).toEqual({ type: 'specified_user', user_ids: [11, 12] })
})

it.each([true, false])('超时通知只引导审批人处理自己的有效待办 %s', async pending => {
  const due = { ...reminder, kind: 'approval_due' }
  vi.spyOn(api, 'get').mockImplementation(async path => path.endsWith('/12')
    ? { ...due, pending, fields: [] } : { rows: [due], next_before_id: null })
  const read = vi.spyOn(api, 'post').mockResolvedValue({ is_read: true })
  render(<FlowInbox />)
  expect(await screen.findByText('审批超时提醒')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^查\s*看$/ }))
  expect(await screen.findByText(pending ? /这项审批已超过办理时限/ : /这项待办已结束/, {}, { timeout: 30000 })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /批准|拒绝/ })).not.toBeInTheDocument()
  await waitFor(() => expect(read).toHaveBeenCalledWith('/v1/my/flow-inbox/12/read'))
}, 120000)
