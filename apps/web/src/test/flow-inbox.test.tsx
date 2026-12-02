import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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
  const user = userEvent.setup()
  render(<FlowInbox />)
  await user.click(await screen.findByRole('button', { name: '查看' }))
  expect(await screen.findByText(/请假申请已到通知步骤/)).toBeVisible()
  await waitFor(() => expect(post).toHaveBeenCalledWith('/v1/my/flow-inbox/12/read'))
  await user.click(screen.getByRole('button', { name: '关闭' }))
  await user.click(screen.getByRole('button', { name: '查看更早的记录' }))
  await waitFor(() => expect(screen.getAllByRole('button', { name: '查看' })).toHaveLength(2))
  await user.click(screen.getAllByRole('button', { name: '查看' })[1])
  expect(await within(screen.getByRole('dialog')).findByText('月薪')).toBeVisible()
  expect(get).toHaveBeenCalledWith('/v1/my/flow-inbox?before_id=12')
})
it('通知步骤保存选中的收件人', () => {
  const step = editedNode({ type: 'notify', name: '通知人事', approver_user: [11, 12] }, null)
  expect(step.approver_rule).toEqual({ type: 'specified_user', user_ids: [11, 12] })
})
