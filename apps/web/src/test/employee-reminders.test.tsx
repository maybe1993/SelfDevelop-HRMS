import { App } from 'antd'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { EmployeeReminders } from '../components/EmployeeReminders'
import PortalPage from '../pages/PortalPage'

configure({ asyncUtilTimeout: 60000 })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
const path = '/v1/my/reminders'
const training = { id: 8, kind: 'training', remind_on: '2026-12-02', message: '培训将于明天开课。', read_at: null }
const punch = { id: 5, kind: 'missing_punch', remind_on: '2026-12-01', message: '请核对当日打卡。', read_at: '2026-12-01T10:00:00Z' }

it('员工从我的提醒查看培训及考勤历史，可标为已读', async () => {
  const get = vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === path) return { rows: [training], next_before_id: 8 }
    if (url === path + '?before_id=8') return { rows: [punch], next_before_id: null }
    if (url.includes('/attendance/summary')) return { period: '2026-12', summary: {}, days: [] }
    if (url.includes('/my/requests/page?')) return { total: 0, page: 1, page_size: 50, items: [] }
    if (url.includes('/capabilities')) return { items: [] }
    return []
  })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ read_at: '2026-12-02T10:00:00Z' })
  render(<App><PortalPage user={{ user_id: 3, employee_id: 3, username: '培训测试员工', roles: ['employee'],
    permissions: ['portal:access'], field_visibility: {} }} /></App>)
  fireEvent.click(await screen.findByRole('tab', { name: '我的提醒' }))
  await screen.findByText(training.message)
  expect(screen.getByText('培训开课提醒')).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: '标为已读' }))
  await waitFor(() => expect(screen.getByText('已读')).toBeInTheDocument())
  expect(post).toHaveBeenCalledWith(path + '/8/read')
  fireEvent.click(screen.getByRole('button', { name: '查看更早的提醒' }))
  await screen.findByText('考勤缺卡提醒')
  expect(screen.getByText(punch.message)).toBeInTheDocument()
  expect(get).toHaveBeenCalledWith(path + '?before_id=8')
})

it('标为已读失败时保留未读状态，员工可以重试', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ rows: [training], next_before_id: null })
  const post = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error()).mockResolvedValue({ read_at: '2026-12-02T11:00:00Z' })
  render(<EmployeeReminders />)
  fireEvent.click(await screen.findByRole('button', { name: '标为已读' }))
  await screen.findByText('暂时未能标为已读，请重试。')
  expect(screen.getByText('未读')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '标为已读' }))
  await screen.findByText('已读')
  expect(post).toHaveBeenCalledTimes(2)
})
