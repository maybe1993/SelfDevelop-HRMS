import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import PayrollPage from '../pages/PayrollPage'

afterEach(() => { cleanup(); vi.restoreAllMocks() })
it('刷新工资资料后仍显示所选月份，与试算按钮保持一致', async () => {
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/v1/payroll/schemes') return [{ id: 1, code: 'PERIOD', name: '月份核对', version: 'v1', status: 'published', effective_from: '2026-01-01' }] as never
    if (path.startsWith('/v1/staff-options/')) return { total: 0, items: [] } as never
    return [] as never
  })
  const who: CurrentUser = { user_id: 1, username: '隔离月份核对', employee_id: 1, roles: ['custom'], permissions: ['payroll:read', 'payroll:calculate'], field_visibility: {'payroll:view_amount': {payroll: 'visible'}} }
  render(<ConfigProvider locale={zhCN}><App><PayrollPage user={who} /></App></ConfigProvider>)
  await screen.findByText('方案：月份核对', {}, { timeout: 10000 })
  const next = dayjs().add(1, 'month')
  fireEvent.click(screen.getByPlaceholderText('请选择月份'))
  // 通过实际月份选择控件，不用替换组件模拟月份。
  if (next.year() !== dayjs().year()) fireEvent.click(screen.getByRole('button', { name: /下一年/ }))
  const month = document.querySelector(`[title="${next.format('YYYY-MM')}"]`)
  expect(month).not.toBeNull()
  fireEvent.click(month!)
  await waitFor(() => expect(screen.getByPlaceholderText('请选择月份')).toHaveValue(next.format('YYYY-MM')))
  fireEvent.click(screen.getByRole('button', { name: '刷新算薪记录' }))
  await waitFor(() => expect(screen.queryByTestId('loading-skeleton')).not.toBeInTheDocument())
  expect(screen.getByRole('button', { name: `试算 ${next.format('YYYY-MM')}` })).toBeInTheDocument()
  expect(screen.getByPlaceholderText('请选择月份')).toHaveValue(next.format('YYYY-MM'))
})
