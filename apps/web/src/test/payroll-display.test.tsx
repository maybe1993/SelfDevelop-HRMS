import { App, Form, type FormInstance } from 'antd'
import dayjs from 'dayjs'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, ApiError, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

const permissions = ['payroll:read','payroll:write','payroll:calculate','payroll:lock','payroll:adjust','payroll:issue_payslip']
const user: CurrentUser = { user_id: 7, username: '合成工资角色', employee_id: 1, roles: ['configured'], permissions, field_visibility: {} }
const visible = {...user, field_visibility: {'payroll:view_amount': {payroll: 'visible' as const}}}
const page = (who: CurrentUser) => <App><PayrollPage user={who} /></App>
const uiWait = { timeout: 90000 }
const catalogPath = '/v1/payroll/variable-catalog'
const rawFormula = 'base_salary * attendance_factor'
const catalog = (salaryName: string) => [{ group: '工资资料', items: [
  { code: 'base_salary', label: salaryName, name: salaryName },
  { code: 'attendance_factor', label: '出勤系数', name: '出勤系数' },
] }]
let amountsHidden: boolean
let formulaOverride: string | undefined
beforeEach(() => {
  amountsHidden = true
  formulaOverride = undefined
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [{id:1,code:'DISPLAY',name:'显示权限核对',version:'v1',status:'published',effective_from:'2026-01-01'}] as never
    if (path === '/v1/payroll/schemes/1/items') return [{id:2,code:'BASE',name:'基本工资',formula:formulaOverride ?? (amountsHidden?'***':'9600'),item_type:'income',calc_order:1,taxable:true}] as never
    if (path === '/v1/payroll/tasks') return [{id:3,whole_task_visible:true,period:'2026-11',status:'locked',employee_count:1,total_net:amountsHidden?'***':'9600',total_tax:amountsHidden?'***':'0'}] as never
    if (path.includes('staff-options') || path.includes('/payroll/tax/')) return {total:0,items:[]} as never
    return [] as never
  })
  vi.spyOn(api, 'post').mockResolvedValue({message:'合成保存成功'} as never)
})
afterEach(() => {cleanup();vi.restoreAllMocks()})

function captureForms() {
  const originalUseForm = Form.useForm
  const forms = new Set<FormInstance>()
  vi.spyOn(Form, 'useForm').mockImplementation((form) => {
    const result = originalUseForm(form)
    forms.add(result[0])
    return result
  })
  return forms
}

async function openFilledSchemeForm() {
  const forms = captureForms()
  render(page(visible))
  fireEvent.click(await screen.findByRole('button', { name: /新建方案/ }, uiWait))
  const dialog = within(await screen.findByRole('dialog', { name: '新建薪资方案' }, uiWait))
  const form = [...forms].find((entry) => entry.getFieldValue('version') === 'v1')
  if (!form) throw new Error('未找到新建薪资方案表单。')
  act(() => {
    form.setFieldsValue({ code: 'DISPLAY', name: '显示权限核对', effective_from: dayjs('2026-12-01') })
  })
  return dialog
}

it('金额不可见时保留工资页面和状态，关闭全部金额维护入口及选人', async () => {
  render(page(user));await screen.findByText('方案：显示权限核对', {}, {timeout:90000})
  expect(screen.getAllByText('¥ ***')).toHaveLength(2)
  expect(screen.queryByText(/按 0 元带入公式/)).not.toBeInTheDocument()
  expect(screen.queryAllByRole('button', {name:/新建方案|新增薪资项|取消发布|试算|锁定|发放工资条/})).toHaveLength(0)
  expect(screen.queryByRole('textbox', { name: '方案版本' })).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox', {name:'选择试算员工'})).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('staff-options'))).toBe(false)
  fireEvent.click(screen.getByRole('button', {name:'个税资料'}))
  await screen.findByText(/当前账号不能查看员工个税金额和填写说明/, {}, {timeout:90000})
  expect(screen.queryByRole('button', {name:'另存个税参数'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'核对员工个税'})).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it('公式中文名称读取失败后可查看和复制原公式，重试后恢复中文名称', async () => {
  formulaOverride = rawFormula
  const readCatalog = vi.fn()
    .mockRejectedValueOnce(new Error('internal catalog error'))
    .mockResolvedValueOnce(catalog('月基本工资'))
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation(path => path === catalogPath ? readCatalog() : originalGet(path))
  const originalCopy = Object.getOwnPropertyDescriptor(document, 'execCommand')
  const copy = vi.fn(() => document.getSelection()?.toString() === rawFormula)
  Object.defineProperty(document, 'execCommand', { configurable: true, value: copy })
  try {
    render(page({ ...visible, permissions: ['payroll:read'] }))
    expect(await screen.findByText('暂时无法读取公式中的中文项目名称。', {}, uiWait)).toBeVisible()
    expect(screen.queryByText(rawFormula)).not.toBeInTheDocument()
    expect(screen.queryByText('internal catalog error', { exact: false })).not.toBeInTheDocument()

    const showFormula = screen.getByRole('button', { name: '查看原公式' })
    fireEvent.click(showFormula)
    // 弹层节点先挂载，动画结束后才可见。必须确认用户能看到原式再点复制。
    await waitFor(() => expect(screen.getByText(rawFormula)).toBeVisible(), { timeout: 15000, interval: 120 })
    fireEvent.click(screen.getByRole('button', { name: '复制原公式' }))
    await waitFor(() => expect(copy).toHaveBeenCalledExactlyOnceWith('copy'), uiWait)
    expect(copy).toHaveReturnedWith(true)
    fireEvent.click(showFormula)

    fireEvent.click(screen.getByRole('button', { name: '重新读取公式名称' }))
    expect(await screen.findByText('月基本工资 * 出勤系数', {}, uiWait)).toBeVisible()
    expect(screen.queryByText('暂时无法读取公式中的中文项目名称。')).not.toBeInTheDocument()
    const formulaRow = within(screen.getByRole('row', { name: /月基本工资/ }))
    fireEvent.click(formulaRow.getByRole('button', { name: '复制原公式' }))
    await waitFor(() => expect(copy).toHaveBeenCalledTimes(2), uiWait)
    expect(copy.mock.results[1]?.value).toBe(true)
    expect(readCatalog).toHaveBeenCalledTimes(2)
    expect(api.post).not.toHaveBeenCalled()
  } finally {
    if (originalCopy) Object.defineProperty(document, 'execCommand', originalCopy)
    else Reflect.deleteProperty(document, 'execCommand')
  }
}, 120000)

it('目录成功返回空列表时保留原公式入口，固定金额仍可查看，页面不自动重试', async () => {
  amountsHidden = false
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation(async path => {
    if (path === '/v1/payroll/schemes/1/items') {
      const items = await originalGet(path) as object[]
      return [...items, { id: 4, code: 'ATT', name: '出勤工资', formula: rawFormula,
        item_type: 'income', calc_order: 2, taxable: true }] as never
    }
    return originalGet(path)
  })
  render(page(visible))
  expect(await screen.findByText('没有可用的公式中文项目名称。', {}, uiWait)).toBeVisible()
  expect(within(screen.getByRole('row', { name: /基本工资/ })).getByText('9600')).toBeVisible()
  expect(screen.getByRole('button', { name: '查看原公式' })).toBeVisible()
  expect(screen.queryByText(rawFormula)).not.toBeInTheDocument()
  expect(get.mock.calls.filter(([path]) => path === catalogPath)).toHaveLength(1)
}, 120000)

it('隐藏金额时即使收到原公式也不显示、不载入名称且无法复制', async () => {
  formulaOverride = rawFormula
  render(page(user))
  expect(await screen.findByRole('row', { name: /基本工资/ }, uiWait)).toBeVisible()
  expect(within(screen.getByRole('row', { name: /基本工资/ })).getByText('***')).toBeVisible()
  expect(screen.queryByText(rawFormula)).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /原公式|重新读取公式名称/ })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.some(([path]) => path === catalogPath)).toBe(false)
}, 120000)

it.each([true, false])('切换账号后，旧公式目录请求结果不影响当前账号（旧请求成功 %s）', async (oldRequestSucceeds) => {
  formulaOverride = rawFormula
  let finishOldCatalog!: () => void
  const oldCatalog = new Promise((resolve, reject) => {
    finishOldCatalog = oldRequestSucceeds
      ? () => resolve(catalog('旧账号工资名称'))
      : () => reject(new Error('旧账号读取失败'))
  })
  const readCatalog = vi.fn()
    .mockReturnValueOnce(oldCatalog)
    .mockResolvedValueOnce(catalog('当前账号工资名称'))
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation(path => path === catalogPath ? readCatalog() : originalGet(path))
  const view = render(page(visible))
  expect(await screen.findByText('正在读取公式中的中文项目名称。', {}, uiWait)).toBeVisible()
  view.rerender(page({ ...visible, user_id: visible.user_id + 1 }))
  expect(await screen.findByText('当前账号工资名称 * 出勤系数', {}, uiWait)).toBeVisible()

  await act(async () => {
    finishOldCatalog()
    await oldCatalog.catch(() => undefined)
  })
  expect(screen.getByText('当前账号工资名称 * 出勤系数')).toBeVisible()
  expect(screen.queryByText(/旧账号工资名称|暂时无法读取公式中的中文项目名称/)).not.toBeInTheDocument()
  expect(readCatalog).toHaveBeenCalledTimes(2)
}, 120000)

it('选中的方案没有薪资项目时提示联系薪资专员', async () => {
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation(path => path === '/v1/payroll/schemes/1/items' ? Promise.resolve([] as never) : originalGet(path))
  render(page(visible))
  expect(await screen.findByText('该方案还没有薪资项目，请联系薪资专员核对。', {}, uiWait)).toBeInTheDocument()
})

it('只收回金额显示许可时销毁旧工资发放确认，恢复后不自动重开', async () => {
  amountsHidden = false
  const view = render(page(visible))
  fireEvent.click(await screen.findByRole('button', {name:'发放工资条'}, {timeout:90000}))
  await screen.findByRole('dialog', {}, {timeout:90000})
  amountsHidden = true;view.rerender(page(user))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), {timeout:90000})
  await screen.findByText('方案：显示权限核对', {}, {timeout:90000})
  expect(screen.queryByRole('button', {name:'发放工资条'})).not.toBeInTheDocument()
  amountsHidden = false;view.rerender(page(visible))
  await screen.findByRole('button', {name:'发放工资条'}, {timeout:90000})
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();expect(api.post).not.toHaveBeenCalled()
})

it('工资折算方式沿用旧方案默认值，仅工作日方式要求有效的工作日历', async () => {
  const calendarPath = '/v1/payroll/scheme-work-calendars'
  const schemePath = '/v1/payroll/schemes'
  const listCalendars = vi.fn()
    .mockRejectedValueOnce(new Error('暂未读取'))
    .mockResolvedValueOnce([{ id: 32, name: '合成公司工作日历' }])
    .mockResolvedValueOnce([])
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation((path) => path === calendarPath ? listCalendars() : originalGet(path))
  const calendarError = '这份工作日历已不可用，请重新选择。'
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, {
    code: 'PAYROLL_WORK_CALENDAR_UNAVAILABLE', message: calendarError,
  }))
  const forms = captureForms()

  render(page(visible))
  expect(await screen.findByText('固定 21.75 天', {}, uiWait)).toBeVisible()
  expect(screen.getByText('8 小时')).toBeVisible()
  fireEvent.click(await screen.findByRole('button', { name: /新建方案/ }, uiWait))
  const dialog = within(await screen.findByRole('dialog', { name: '新建薪资方案' }, uiWait))
  const createButton = () => dialog.getByRole('button', { name: /^创\s*建$/ })
  const choose = async (field: string, option: string) => {
    await waitFor(() => expect(dialog.getByRole('combobox', { name: field })).toBeEnabled(), uiWait)
    fireEvent.mouseDown(dialog.getByRole('combobox', { name: field }))
    fireEvent.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }, uiWait))
  }
  expect(await dialog.findByText('固定 21.75 天', { selector: '.ant-select-selection-item' }, uiWait)).toBeInTheDocument()
  const schemeForm = [...forms].find((form) => form.getFieldValue('day_count_mode') !== undefined)
  expect(schemeForm?.getFieldValue('day_count_mode')).toBe('fixed_21_75')
  expect(dialog.getByRole('textbox', { name: '方案版本' })).toHaveValue('v1')
  expect(dialog.getByRole('textbox', { name: '每日标准工时' })).toHaveValue('8')
  await waitFor(() => expect(dialog.getByText('用于计算时薪和按时薪计发的加班费。已锁定工资保留原计算结果。')).toBeVisible(), uiWait)
  expect(listCalendars).not.toHaveBeenCalled()
  await choose('工资折算方式', '工作日天数')
  expect(await dialog.findByText('工作日历未能读取。', {}, uiWait)).toBeInTheDocument()
  expect(createButton()).toBeDisabled()
  fireEvent.click(dialog.getByRole('button', { name: '重新读取' }))
  await waitFor(() => expect(dialog.getByRole('combobox', { name: '工作日历' })).toBeEnabled(), uiWait)
  expect(createButton()).toBeDisabled()
  await choose('工作日历', '合成公司工作日历')
  act(() => {
    schemeForm!.setFieldsValue({ code: 'WORK-DAYS', name: '合成折算方案', effective_from: dayjs('2026-12-01') })
  })
  await waitFor(() => expect(createButton()).toBeEnabled(), uiWait)
  fireEvent.click(createButton())
  expect(await screen.findByText(calendarError, {}, uiWait)).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledWith(schemePath, expect.objectContaining({ day_count_mode: 'workdays', work_calendar_id: 32 }))
  expect(await dialog.findByText('没有可用的工作日历。请联系考勤管理员在考勤设置中维护，再点“重新读取”。', {}, uiWait)).toBeInTheDocument()
  expect(createButton()).toBeDisabled()

  await choose('工资折算方式', '排班天数')
  await waitFor(() => expect(dialog.queryByRole('combobox', { name: '工作日历' })).not.toBeInTheDocument(), uiWait)
  await waitFor(() => expect(createButton()).toBeEnabled(), uiWait)
  fireEvent.click(createButton())
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2), uiWait)
  expect(vi.mocked(api.post).mock.calls[1]?.[1]).toEqual(expect.objectContaining({
    code: 'WORK-DAYS', day_count_mode: 'scheduled_days', daily_work_hours: '8',
  }))
  expect(vi.mocked(api.post).mock.calls[1]?.[1]).not.toHaveProperty('work_calendar_id')
  expect(vi.mocked(api.post).mock.calls[1]?.[1]).not.toHaveProperty('version')
  expect(listCalendars).toHaveBeenCalledTimes(3)
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '新建薪资方案' })).not.toBeInTheDocument(), uiWait)
}, 120000)

it('同一编码可创建另一个版本并设置 7.5 小时，版本去空格后选中并可切回旧版', async () => {
  const schemePath = '/v1/payroll/schemes'
  const version = '2026-12-salary02'
  const newScheme = { id: 2, code: 'DISPLAY', name: '显示权限核对', version,
    status: 'draft', effective_from: '2026-12-01', daily_work_hours: '7.50' }
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  let created = false
  get.mockImplementation(async path => {
    if (path === schemePath && created) {
      const schemes = await originalGet(path) as object[]
      return [...schemes, newScheme] as never
    }
    if (path === `${schemePath}/2/items`) return [{ id: 15, code: 'BASE', name: '新版工资项目',
      formula: '9500', item_type: 'income', calc_order: 1, taxable: true }] as never
    return originalGet(path)
  })
  vi.mocked(api.post).mockImplementationOnce(async () => {
    created = true
    return { id: newScheme.id, code: newScheme.code, name: newScheme.name, status: newScheme.status } as never
  })

  const dialog = await openFilledSchemeForm()
  fireEvent.change(dialog.getByRole('textbox', { name: '方案版本' }), { target: { value: ` ${version} ` } })
  fireEvent.change(dialog.getByRole('textbox', { name: '每日标准工时' }), { target: { value: '7.5' } })
  fireEvent.click(dialog.getByRole('button', { name: /^创\s*建$/ }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(schemePath, {
    code: 'DISPLAY', name: '显示权限核对', version, effective_from: '2026-12-01',
    description: undefined, day_count_mode: 'fixed_21_75', daily_work_hours: '7.5',
  }), uiWait)
  expect(await screen.findByText('新版工资项目', {}, uiWait)).toBeVisible()
  expect(screen.getByText('7.50 小时')).toBeVisible()
  expect(screen.getByText(`显示权限核对（${version}）`, { selector: '.ant-select-selection-item' })).toBeVisible()
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '选择薪资方案' }))
  fireEvent.click(await screen.findByText('显示权限核对（v1）', { selector: '.ant-select-item-option-content' }, uiWait))
  expect(await screen.findByText('基本工资', {}, uiWait)).toBeVisible()
  expect(screen.queryByText('新版工资项目')).not.toBeInTheDocument()
  expect(screen.getByText('8 小时')).toBeVisible()
}, 120000)

it.each([
  { label: '空白', value: '   ', message: '请输入方案版本。' },
  { label: '超过十六个字符', value: ' 12345678901234567 ', message: '方案版本最多填写 16 个字符。' },
])('$label 版本在表单中提示并禁止提交', async ({ value, message }) => {
  const dialog = await openFilledSchemeForm()
  const versionInput = dialog.getByRole('textbox', { name: '方案版本' })
  fireEvent.change(versionInput, { target: { value } })
  fireEvent.click(dialog.getByRole('button', { name: /^创\s*建$/ }))
  expect(await dialog.findByText(message, {}, uiWait)).toBeVisible()
  expect(versionInput).toHaveAttribute('aria-invalid', 'true')
  expect(api.post).not.toHaveBeenCalled()
}, 120000)

it.each([
  { label: '空白', value: '', message: '请输入每日标准工时。' },
  ...['0', '-1', '24.01', '7.501'].map(value => ({
    label: value, value, message: '每日标准工时须大于 0 且不超过 24 小时，最多两位小数。',
  })),
])('每日标准工时 $label 在表单中提示并禁止提交', async ({ value, message }) => {
  const dialog = await openFilledSchemeForm()
  const hoursInput = dialog.getByRole('textbox', { name: '每日标准工时' })
  fireEvent.change(hoursInput, { target: { value } })
  fireEvent.click(dialog.getByRole('button', { name: /^创\s*建$/ }))
  expect(await dialog.findByText(message, {}, uiWait)).toBeVisible()
  expect(hoursInput).toHaveAttribute('aria-invalid', 'true')
  expect(api.post).not.toHaveBeenCalled()
}, 120000)

it('工资只读账号可查看方案标准工时', async () => {
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation(async path => path === '/v1/payroll/schemes' ? [{
    id: 1, code: 'DISPLAY', name: '显示权限核对', version: 'v1', status: 'published',
    effective_from: '2026-01-01', daily_work_hours: '7.50',
  }] as never : originalGet(path))
  render(page({ ...visible, permissions: ['payroll:read'] }))
  expect(await screen.findByText('7.50 小时', {}, uiWait)).toBeVisible()
  expect(screen.queryByRole('button', { name: /新建方案/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: '每日标准工时' })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

it.each(['position_salary', 'meal_allowance', 'performance_bonus'])('已发布方案引用 %s 时提醒核对档案金额', async (code) => {
  amountsHidden = false
  const get = vi.mocked(api.get)
  const originalGet = get.getMockImplementation()!
  get.mockImplementation(path => path === '/v1/payroll/schemes/1/items'
    ? Promise.resolve([{ id: 2, code: 'BASE', name: '示例工资', formula: 'base_salary + ' + code,
        item_type: 'income', calc_order: 1, taxable: true }] as never)
    : originalGet(path))
  render(page(visible))
  expect(await screen.findByText(/按 0 元带入公式/, {}, uiWait)).toBeVisible()
  expect(api.post).not.toHaveBeenCalled()
})
