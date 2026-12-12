import { Form } from 'antd'
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import PerformancePage, { parseScores } from '../pages/PerformancePage'

configure({ asyncUtilTimeout: 90000 })
const period = { id: 5, name: '年度考核', start_date: '2026-01-01', end_date: '2026-12-31',
  training: 20, completion: 50, exams: 30, hours: 20 }
const row = { employee_no: '001', name: '演示员工', assigned: 0, version: 1, status: 'excluded',
  other_score: 85, overall_score: 85, training_score: null, rates: {completion: null, exams: null, hours: null} }
const user = (permissions: string[]): CurrentUser => ({ user_id: 5, employee_id: 8, username: '演示负责人', roles: [], permissions })
const reader = user(['performance:read'])
const scorer = user(['performance:read', 'performance:score'])
const configurator = user(['performance:read', 'performance:configure'])
const periodsPath = '/v1/performance/periods'
const scoresPath = periodsPath + '/5/scores'
const resultsPath = periodsPath + '/5/results?page=1&q='
afterEach(() => { cleanup(); vi.restoreAllMocks() })

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}

function chooseCsv(container: HTMLElement, contents: string) {
  const file = new File([contents], '演示绩效.csv', { type: 'text/csv' })
  // jsdom 的 File 版本可能只提供 FileReader，仍读取真实的文件字节。
  if (typeof file.text !== 'function') {
    Object.defineProperty(file, 'text', { value: () => new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = () => reject(reader.error)
      reader.readAsText(file)
    }) })
  }
  const input = container.querySelector('input[type="file"]')
  expect(input).not.toBeNull()
  fireEvent.change(input!, { target: { files: [file] } })
}

it('只读角色只看到获准员工的成绩，不显示登记和导入操作', async () => {
  vi.spyOn(api, 'get').mockImplementation(async p => (p.endsWith('/periods') ? [period] : { items: [row], total: 1 }) as never)
  render(<PerformancePage user={user(['performance:read'])} />)
  expect(await screen.findByText('当期无培训任务')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '更正分数' })).toBeNull()
  expect(screen.queryByRole('button', { name: '导入其他绩效分数' })).toBeNull()
  expect(screen.queryByRole('button', { name: '新建考核期' })).toBeNull()
})

it('绩效负责人能更正分数，保存时校对所看的成绩版本', async () => {
  vi.spyOn(api, 'get').mockImplementation(async p => (p.endsWith('/periods') ? [period] : { items: [row], total: 1 }) as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({saved: 1})
  render(<PerformancePage user={user(['performance:read', 'performance:score'])} />)
  fireEvent.click(await screen.findByRole('button', { name: '更正分数' }))
  fireEvent.change(await screen.findByRole('spinbutton', {name: '其他绩效分数'}), {target: {value: '90'}})
  fireEvent.click(screen.getByRole('button', {name: /OK|确\s*定/}))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/v1/performance/periods/5/scores',
    {rows: [{employee_no: '001', score: '90', expected_version: 1}]}))
})

it('导入保留工号前导零，重复工号和空白分数须先核对', () => {
  expect(parseScores('工号,其他绩效分数\n001,0')).toEqual([{ employee_no: '001', score: '0' }])
  expect(() => parseScores('工号,其他绩效分数\n001,0\n001,50')).toThrow()
  expect(() => parseScores('工号,其他绩效分数\n001,')).toThrow()
})

it.each([undefined, user(['performance:score', 'performance:configure'])])('无绩效查看权限时直接访问也不请求数据', current => {
  const get = vi.spyOn(api, 'get').mockResolvedValue([] as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({} as never)
  render(<PerformancePage user={current} />)
  expect(screen.getByText('无权访问该功能')).toBeVisible()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /新建考核期|导入其他绩效分数/ })).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalled()
  expect(post).not.toHaveBeenCalled()
})

it.each([
  '正常提交',
  '取消后重开',
  '只收回配置权限',
  '关闭页面',
] as const)('新建考核期在异步校验结束时处理%s', async scenario => {
  const payload = {
    name: '新季度考核', start_date: '2027-01-01', end_date: '2027-03-31',
    training: 20, completion: 50, exams: 30, hours: 20,
  }
  const pending = deferred<typeof payload>()
  const validation = vi.fn(() => pending.promise)
  const useForm = Form.useForm
  vi.spyOn(Form, 'useForm').mockImplementation(form => {
    const result = useForm(form)
    vi.spyOn(result[0], 'validateFields').mockImplementation(validation as never)
    return result
  })
  const get = vi.spyOn(api, 'get').mockImplementation(async path =>
    (path === periodsPath ? [period] : { items: [row], total: 1 }) as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({ ...payload, id: 6 } as never)
  const view = render(<PerformancePage user={configurator} />)
  await screen.findByText('演示员工')
  const open = () => fireEvent.click(screen.getByRole('button', { name: '新建考核期' }))
  open()
  const dialog = within(await screen.findByRole('dialog'))
  const ok = dialog.getByRole('button', { name: /^(OK|确\s*定)$/ })
  fireEvent.click(ok)
  fireEvent.click(ok)
  expect(validation).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()

  if (scenario === '取消后重开') {
    fireEvent.click(dialog.getByRole('button', { name: /^(Cancel|取\s*消)$/ }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    open()
    await screen.findByRole('dialog')
  } else if (scenario === '只收回配置权限') {
    view.rerender(<PerformancePage user={reader} />)
    expect(await screen.findByText('演示员工')).toBeVisible()
    expect(screen.queryByRole('button', { name: '新建考核期' })).not.toBeInTheDocument()
  } else if (scenario === '关闭页面') {
    view.unmount()
  }

  await act(async () => { pending.resolve(payload) })
  if (scenario === '正常提交') {
    expect(post).toHaveBeenCalledExactlyOnceWith(periodsPath, payload)
    await waitFor(() => expect(get).toHaveBeenCalledWith(periodsPath + '/6/results?page=1&q='))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  } else {
    expect(post).not.toHaveBeenCalled()
    if (scenario === '取消后重开') {
      const reopened = within(screen.getByRole('dialog'))
      fireEvent.click(reopened.getByRole('button', { name: /^(OK|确\s*定)$/ }))
      await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith(periodsPath, payload))
    } else {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    }
  }
})

it('只收回录入权限时关闭手工表单，恢复后旧 CSV 批次仍不能提交', async () => {
  vi.spyOn(api, 'get').mockImplementation(async path =>
    (path === periodsPath ? [period] : { items: [row], total: 1 }) as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({ saved: 1 })
  const view = render(<PerformancePage user={scorer} />)
  await screen.findByText('演示员工')
  chooseCsv(view.container, '工号,其他绩效分数\n002,76')
  const oldConfirmation = await screen.findByRole('button', { name: '确认导入 1 人' })
  fireEvent.click(screen.getByRole('button', { name: '更正分数' }))
  await screen.findByRole('dialog')

  view.rerender(<PerformancePage user={reader} />)
  expect(await screen.findByText('演示员工')).toBeVisible()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /确认导入|更正分数/ })).not.toBeInTheDocument()
  fireEvent.click(oldConfirmation)
  expect(post).not.toHaveBeenCalled()

  view.rerender(<PerformancePage user={scorer} />)
  expect(await screen.findByRole('button', { name: '更正分数' })).toBeVisible()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /确认导入/ })).not.toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

it('取消待确认的 CSV 后不提交，仍可重新选文件', async () => {
  vi.spyOn(api, 'get').mockImplementation(async path =>
    (path === periodsPath ? [period] : { items: [row], total: 1 }) as never)
  const post = vi.spyOn(api, 'post').mockResolvedValue({ saved: 1 })
  const view = render(<PerformancePage user={scorer} />)
  await screen.findByRole('button', { name: '导入其他绩效分数' })
  chooseCsv(view.container, '工号,其他绩效分数\n002,76')
  await screen.findByRole('button', { name: '确认导入 1 人' })
  fireEvent.click(screen.getByRole('button', { name: '取消导入' }))
  expect(screen.queryByRole('button', { name: /确认导入/ })).not.toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
  chooseCsv(view.container, '工号,其他绩效分数\n003,0\n004,63')
  expect(await screen.findByRole('button', { name: '确认导入 2 人' })).toBeVisible()
  expect(post).not.toHaveBeenCalled()
})

it('用页面确认两行 CSV 只提交一次，随后重新读取并显示保存的分数', async () => {
  const people = [
    { ...row, employee_no: '002', name: '演示员工甲', version: 0, other_score: null, overall_score: null },
    { ...row, employee_no: '003', name: '演示员工乙', version: 0, other_score: null, overall_score: null },
  ]
  const stored = [
    { ...people[0], version: 1, other_score: '76.25', overall_score: '76.25' },
    { ...people[1], version: 1, other_score: '0', overall_score: '0' },
  ]
  const submitted = deferred<{ saved: number }>()
  let saved = false
  const get = vi.spyOn(api, 'get').mockImplementation(async path =>
    (path === periodsPath ? [period] : { items: saved ? stored : people, total: 2 }) as never)
  const post = vi.spyOn(api, 'post').mockImplementation(async () => {
    const response = await submitted.promise
    saved = true
    return response as never
  })
  const view = render(<PerformancePage user={scorer} />)
  await screen.findByText('演示员工甲')
  fireEvent.click(screen.getByRole('button', { name: '导入其他绩效分数' }))
  chooseCsv(view.container, '工号,其他绩效分数\n002,76.25\n003,0')
  const confirm = await screen.findByRole('button', { name: '确认导入 2 人' })
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(confirm)
  fireEvent.click(confirm)
  expect(post).toHaveBeenCalledExactlyOnceWith(scoresPath, {
    rows: [{ employee_no: '002', score: '76.25' }, { employee_no: '003', score: '0' }],
  })
  await act(async () => { submitted.resolve({ saved: 2 }) })
  expect(await screen.findByText('已保存 2 名员工的成绩。')).toBeVisible()
  const first = within(screen.getByText('演示员工甲').closest('tr')!)
  const second = within(screen.getByText('演示员工乙').closest('tr')!)
  await waitFor(() => {
    expect(first.getAllByText('76.25')).toHaveLength(2)
    expect(second.getAllByText('0')).toHaveLength(2)
  })
  expect(get.mock.calls.filter(([path]) => path === resultsPath)).toHaveLength(2)
  expect(screen.queryByRole('button', { name: /确认导入/ })).not.toBeInTheDocument()
  expect(post).toHaveBeenCalledTimes(1)
})
