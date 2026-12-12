import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { CurrentUser } from '../api/client'
import { scheduleApi } from '../api/schedule'
import SchedulePage from '../pages/SchedulePage'

vi.mock('../components/ScheduleWeeklyWarnings', () => ({ ScheduleWeeklyWarnings: () => null }))
vi.mock('../components/SchedulePeriodWarnings', () => ({ SchedulePeriodWarnings: () => null }))

const MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const READ = 'attendance:read', EXPORT = 'attendance:schedule_export'
configure({ asyncUtilTimeout: 10000 })
let waitForRevoke: (() => Promise<void>) | undefined

beforeEach(() => {
  vi.spyOn(scheduleApi, 'listSchedule').mockImplementation(async ({ start_date }) => ({ items: [{
    employee_id: 2, work_date: start_date.slice(0, 7) + '-15', shift_id: 11,
    shift_name: '演示白班', shift_code: 'DAY', source: 'manual',
  }] }))
  vi.spyOn(scheduleApi, 'employees').mockResolvedValue({ total: 1, items: [{ id: 2, employee_no: '000E002', name: '=演示员工' }] })
  vi.spyOn(scheduleApi, 'shifts').mockResolvedValue([{ id: 11, name: '演示白班', code: 'DAY', standard_minutes: 480, crosses_midnight: false }])
})

afterEach(async () => {
  try { await waitForRevoke?.() } finally {
    waitForRevoke = undefined
    cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals()
  }
})

function page(permissions: string[]) {
  const user: CurrentUser = { user_id: 7, username: '部门排班查看人员', employee_id: 2,
    is_super: false, data_scope_unrestricted: false, roles: ['department_readonly'], permissions }
  return render(<ConfigProvider locale={zhCN}><App><SchedulePage user={user} /></App></ConfigProvider>)
}

function watchDownloads() {
  const create = vi.fn((_: Blob | MediaSource) => 'blob:schedule-download-test'), revoke = vi.fn()
  const NativeURL = URL
  vi.stubGlobal('URL', class extends NativeURL { static createObjectURL = create; static revokeObjectURL = revoke })
  const links: { filename: string; href: string; attached: boolean }[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    links.push({ filename: this.download, href: this.href, attached: document.body.contains(this) })
  })
  waitForRevoke = () => waitFor(() => expect(revoke).toHaveBeenCalledTimes(create.mock.calls.length), { timeout: 6000 })
  return { create, revoke, links }
}

function readBytes(blob: Blob): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(reader.error)
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
    reader.readAsArrayBuffer(blob)
  })
}

async function pickNextMonth() {
  const next = dayjs().add(1, 'month')
  fireEvent.click(screen.getByPlaceholderText('请选择月份'))
  if (next.year() !== dayjs().year()) fireEvent.click(screen.getByRole('button', { name: /下一年/ }))
  const choice = document.querySelector(`[title="${next.format('YYYY-MM')}"]`)
  expect(choice).not.toBeNull()
  fireEvent.click(choice!)
  await waitFor(() => expect(screen.getByPlaceholderText('请选择月份')).toHaveValue(next.format('YYYY-MM')))
  await waitFor(() => expect(scheduleApi.listSchedule).toHaveBeenLastCalledWith({
    start_date: next.startOf('month').format('YYYY-MM-DD'), end_date: next.endOf('month').format('YYYY-MM-DD'),
  }))
  await screen.findByText('演示白班')
  return next.format('YYYY-MM')
}

it('部门只读加导出权限可选月，按正式下载通路保留完整响应字节及正确文件名', async () => {
  const selected = dayjs().add(1, 'month').format('YYYY-MM')
  // 这里只检查下载字节不变；真实 Excel 结构和人员范围由后台回读检查负责。
  const bytes = new Uint8Array([0, 0xff, 0x80, ...new TextEncoder().encode(`${selected}|000E002|=演示员工|演示白班`)])
  const workbook = new Blob([bytes], { type: MIME })
  const fetch = vi.fn(async () => ({ ok: true, status: 200,
    headers: new Headers({ 'Content-Type': MIME, 'Content-Disposition': `attachment; filename="schedule-${selected}.xlsx"` }),
    blob: async () => workbook,
  } as Response))
  vi.stubGlobal('fetch', fetch)
  const download = watchDownloads()
  page([READ, EXPORT])
  await screen.findByText('演示白班')
  for (const label of ['批量排班', '按分组补排', '倒班循环排班', '清空本月']) {
    expect(screen.queryByRole('button', { name: label })).not.toBeInTheDocument()
  }
  expect(await pickNextMonth()).toBe(selected)
  fireEvent.click(await screen.findByRole('button', { name: '导出本月排班' }))
  await waitFor(() => expect(download.links).toHaveLength(1))
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(fetch).toHaveBeenCalledWith(`/api/v1/attendance/schedule/export?month=${selected}`, expect.objectContaining({
    method: 'GET', credentials: 'same-origin', cache: 'no-store',
  }))
  expect(download.links).toEqual([{ filename: `${selected} 员工排班.xlsx`, href: 'blob:schedule-download-test', attached: true }])
  expect(download.create).toHaveBeenCalledTimes(1)
  const saved = download.create.mock.calls[0][0]
  expect(saved).toBeInstanceOf(Blob)
  if (!(saved instanceof Blob)) throw new Error('下载内容不是文件。')
  expect(saved.type).toBe(MIME)
  expect(await readBytes(saved)).toEqual(bytes)
  expect(document.querySelector('a[download]')).not.toBeInTheDocument()
}, 30000)

it.each([
  { label: '缺少导出资格', permissions: [READ] },
  { label: '缺少考勤查看资格', permissions: [EXPORT] },
  { label: '两项资格都没有', permissions: [] },
])('$label时不能触发下载', async ({ permissions }) => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const download = watchDownloads()
  page(permissions)
  if (permissions.includes(READ)) {
    await screen.findByText('演示白班')
    await pickNextMonth()
  } else {
    expect(await screen.findByText('当前账号没有排班或请假记录的查看权限。')).toBeVisible()
    expect(scheduleApi.listSchedule).not.toHaveBeenCalled()
  }
  expect(screen.queryByRole('button', { name: '导出本月排班' })).not.toBeInTheDocument()
  expect(fetch).not.toHaveBeenCalled()
  expect(download.create).not.toHaveBeenCalled()
  expect(download.links).toEqual([])
}, 30000)

it('服务器拒绝导出时说明原因，不创建空文件或下载链接', async () => {
  const reason = '当前账号不能导出排班，请联系考勤管理员。'
  const fetch = vi.fn(async () => ({ ok: false, status: 403,
    json: async () => ({ code: 'FORBIDDEN', message: reason }),
  } as Response))
  vi.stubGlobal('fetch', fetch)
  const download = watchDownloads()
  page([READ, EXPORT])
  await screen.findByText('演示白班')
  fireEvent.click(screen.getByRole('button', { name: '导出本月排班' }))
  await screen.findByText(reason)
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(download.create).not.toHaveBeenCalled()
  expect(download.links).toEqual([])
}, 30000)
