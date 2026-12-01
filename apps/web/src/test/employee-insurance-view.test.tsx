import { App } from 'antd'
import { cleanup, configure, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { portalApi } from '../api/portal'
import { MyInsurancePanel } from '../components/MyInsurancePanel'
import PortalPage from '../pages/PortalPage'

configure({ asyncUtilTimeout: 90000 })
afterEach(() => { cleanup(); vi.restoreAllMocks() })
it.each([['portal:access'], ['portal:access','insurance:read']])('从员工中心只读本人参保，普通角色或兼任经办均适用 %s', async (...permissions) => {
  const result = vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path.includes('/my/insurance?period=')) return { period: path.split('period=')[1], status: 'covered', policy_name: '本人的合成参保政策',
      declared_base: '6500.00', base_used: '6000.00', si_employee: '590.00', hf_employee: '300.00' } as never
    if (path.includes('/attendance/summary')) return { summary: {}, days: [] } as never
    if (path.includes('/my/requests/page?')) return { page: 1, page_size: 50, items: [], total: 0 } as never
    if (path.includes('/capabilities')) return { items: [] } as never
    return [] as never
  })
  const post = vi.spyOn(api, 'post')
  render(<App><PortalPage user={{ user_id: 31, employee_id: 9, username: '参保样本', roles: ['configured'], permissions }} /></App>)
  fireEvent.click(await screen.findByRole('tab', {name:'更多'}))
  expect(await screen.findByText('本人的合成参保政策')).toBeInTheDocument()
  expect(screen.getByText('6500.00')).toBeInTheDocument(); expect(screen.getByText('6000.00')).toBeInTheDocument()
  expect(result.mock.calls.some(([path]) => path.includes('/v1/my/insurance?period='))).toBe(true)
  expect(post.mock.calls.some(([path]) => path.includes('/insurance/preview'))).toBe(false)
})
it('待核对、无记录和临时读取失败分别显示，重试时不带入上一个月', async () => {
  const fetch = vi.spyOn(portalApi,'insurance').mockResolvedValueOnce({period:'2026-11',status:'no_enrollment'})
    .mockRejectedValueOnce(new Error('读取失败')).mockResolvedValueOnce({period:'2026-12',status:'needs_review'})
  const view = render(<MyInsurancePanel key="11" period="2026-11" />)
  expect(await screen.findByText('本月月底没有适用的本人参保记录。')).toBeInTheDocument()
  view.rerender(<MyInsurancePanel key="12" period="2026-12" />)
  expect(await screen.findByText('读取失败')).toBeInTheDocument(); expect(screen.queryByText('本月月底没有适用的本人参保记录。')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name:'重新读取' }))
  expect(await screen.findByText('本月的参保资料需要 HR 核对。')).toBeInTheDocument()
  expect(fetch).toHaveBeenLastCalledWith('2026-12')
})
