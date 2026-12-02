import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser, type DownloadResponse } from '../api/client'
import type { RosterItem } from '../api/hr'
import HrRosterPage from '../pages/HrRosterPage'

configure({ asyncUtilTimeout: 60000 })
let waitForDownloadCleanup: (() => Promise<void>) | undefined

afterEach(async () => {
  try {
    await waitForDownloadCleanup?.()
  } finally {
    waitForDownloadCleanup = undefined
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})

const read = 'employee:read'
const exportPermission = 'employee:roster_export'
const person = (id: number, permissions: string[]): CurrentUser => ({
  user_id: id, username: '人事测试' + id, employee_id: id, roles: ['hr'], permissions,
  field_visibility: {},
})
const page = (user: CurrentUser) => <ConfigProvider locale={zhCN}><App><HrRosterPage user={user} /></App></ConfigProvider>
const exporter = person(1, [read, exportPermission])
const exportButton = () => screen.getByRole('button', { name: /导出花名册/ })
const workbook: DownloadResponse = {
  blob: new Blob(['test-workbook']), disposition: '', contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}

function rosterFixture(count: number) {
  const rows: RosterItem[] = Array.from({ length: count }, (_, index) => ({
    id: index + 1, employee_no: 'E' + String(index + 1).padStart(3, '0'), name: '花名册员工' + (index + 1),
    department_id: 7, department_name: '测试人事部', position_id: null, position_name: null,
    status: 'active', status_label: '在职', hire_date: null, leave_date: null, tenure: null,
    contract: null, phone: null, email: null, gender: null, id_card_masked: null, emergency_contact: null, emergency_phone: null,
  }))
  const queries: URLSearchParams[] = []
  vi.spyOn(api, 'get').mockImplementation(async (path) => {
    const [endpoint, search] = path.split('?')
    if (endpoint === '/v1/departments') return [{ id: 7, name: '测试人事部' }] as never
    if (endpoint !== '/v1/hr/roster') return [] as never
    const q = new URLSearchParams(search)
    queries.push(q)
    const filtered = rows.filter(row =>
      (!q.get('keyword') || row.name.includes(q.get('keyword')!) || row.employee_no.includes(q.get('keyword')!)) &&
      (!q.get('status') || row.status === q.get('status')) &&
      (!q.get('department_id') || String(row.department_id) === q.get('department_id')),
    )
    const size = Number(q.get('page_size'))
    const start = (Number(q.get('page')) - 1) * size
    return { total: filtered.length, items: filtered.slice(start, start + size) } as never
  })
  return queries
}

function watchDownloads() {
  const createUrl = vi.fn(() => 'blob:roster-test')
  const revokeUrl = vi.fn()
  // 页面会延后释放下载地址，等实际回调结束后再恢复浏览器模拟。
  waitForDownloadCleanup = () => waitFor(() => expect(revokeUrl).toHaveBeenCalledTimes(createUrl.mock.calls.length))
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createUrl
    static revokeObjectURL = revokeUrl
  })
  const links: { href: string; filename: string }[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    links.push({ href: this.href, filename: this.download })
  })
  return { createUrl, links }
}

async function selectFilter(placeholder: string, option: string) {
  const select = screen.getByText(placeholder, { selector: '.ant-select-selection-placeholder' }).closest('.ant-select')!
  fireEvent.mouseDown(select.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }))
}

it('可翻到第51位员工，从第三页按姓名搜索后回到第一页', async () => {
  const queries = rosterFixture(51)
  render(page(person(1, [read])))
  await screen.findByText('花名册员工1')
  expect(screen.queryByText('花名册员工51')).not.toBeInTheDocument()
  fireEvent.click(screen.getByTitle('3'))
  await screen.findByText('花名册员工51')
  expect(queries.at(-1)?.get('page')).toBe('3')
  const search = screen.getByPlaceholderText('搜索工号或姓名')
  fireEvent.change(search, { target: { value: '花名册员工51' } })
  fireEvent.keyDown(search, { key: 'Enter', code: 'Enter', keyCode: 13 })
  await screen.findByText('共 1 人')
  expect(queries.at(-1)?.get('page')).toBe('1')
  expect(queries.at(-1)?.get('keyword')).toBe('花名册员工51')
  expect(screen.getByText('花名册员工51')).toBeInTheDocument()
})

it('导出采用当前姓名、部门和状态筛选，位于第三页也导出全部匹配员工', async () => {
  rosterFixture(51)
  const download = vi.spyOn(api, 'download').mockResolvedValue(workbook)
  const { createUrl, links } = watchDownloads()
  render(page(exporter))
  await screen.findByText('花名册员工1')
  const search = screen.getByPlaceholderText('搜索工号或姓名')
  fireEvent.change(search, { target: { value: '花名册' } })
  fireEvent.keyDown(search, { key: 'Enter', code: 'Enter', keyCode: 13 })
  await selectFilter('全部状态', '在职')
  await selectFilter('全部部门', '测试人事部')
  fireEvent.click(await screen.findByTitle('3'))
  await screen.findByText('花名册员工51')
  fireEvent.click(exportButton())
  await waitFor(() => expect(links).toHaveLength(1))
  const [endpoint, filter] = download.mock.calls[0][0].split('?')
  expect(endpoint).toBe('/v1/hr/roster/export')
  expect(Object.fromEntries(new URLSearchParams(filter))).toEqual({ keyword: '花名册', status: 'active', department_id: '7' })
  expect(createUrl).toHaveBeenCalledWith(workbook.blob)
  expect(links[0]).toEqual({ href: 'blob:roster-test', filename: '人事花名册.xlsx' })
})

it.each([
  { label: '只有查看权', permissions: [read] },
  { label: '可以维护员工', permissions: [read, 'employee:write'] },
  { label: '缺少花名册查看权', permissions: [exportPermission] },
])('只有查看和导出两项权限齐全才显示下载按钮：$label', async ({ permissions }) => {
  rosterFixture(1)
  const download = vi.spyOn(api, 'download')
  render(page(person(1, permissions)))
  if (permissions.includes(read)) await screen.findByText('花名册员工1')
  expect(screen.queryByRole('button', { name: /导出花名册/ })).not.toBeInTheDocument()
  expect(download).not.toHaveBeenCalled()
})

it('下载失败后显示原因，可用原按钮重试并只保存一次文件', async () => {
  rosterFixture(1)
  const download = vi.spyOn(api, 'download').mockRejectedValueOnce(new Error('导出失败，请重试。')).mockResolvedValueOnce(workbook)
  const { links } = watchDownloads()
  render(page(exporter))
  await screen.findByText('花名册员工1')
  fireEvent.click(exportButton())
  await screen.findByText('导出失败，请重试。')
  expect(links).toHaveLength(0)
  fireEvent.click(exportButton())
  await waitFor(() => expect(links).toHaveLength(1))
  expect(download).toHaveBeenCalledTimes(2)
})

it('两个账号都有导出权，切换账号后原账号等待中的花名册也不会下载', async () => {
  rosterFixture(1)
  let finish!: (data: DownloadResponse) => void
  const pending = new Promise<DownloadResponse>(resolve => { finish = resolve })
  const download = vi.spyOn(api, 'download').mockReturnValueOnce(pending).mockResolvedValueOnce(workbook)
  const { createUrl, links } = watchDownloads()
  const view = render(page(exporter))
  await screen.findByText('花名册员工1')
  fireEvent.click(exportButton())
  await waitFor(() => expect(download).toHaveBeenCalledTimes(1))
  view.rerender(page(person(2, [read, exportPermission])))
  await screen.findByText('花名册员工1')
  await act(async () => { finish(workbook); await pending })
  expect(createUrl).not.toHaveBeenCalled()
  expect(links).toHaveLength(0)
  fireEvent.click(exportButton())
  await waitFor(() => expect(links).toHaveLength(1))
  expect(download).toHaveBeenCalledTimes(2)
})

it('刚输入姓名直接导出也采用该姓名，重置后清空搜索框', async () => {
  rosterFixture(51)
  const download = vi.spyOn(api, 'download').mockResolvedValue(workbook)
  watchDownloads()
  render(page(exporter))
  await screen.findByText('花名册员工1')
  const search = screen.getByPlaceholderText('搜索工号或姓名')
  fireEvent.change(search, { target: { value: '花名册员工51' } })
  fireEvent.click(exportButton())
  await screen.findByText('共 1 人')
  expect(new URLSearchParams(download.mock.calls[0][0].split('?')[1]).get('keyword')).toBe('花名册员工51')
  fireEvent.click(screen.getByRole('button', { name: /重\s*置/ }))
  await screen.findByText('共 51 人')
  expect(search).toHaveValue('')
})
