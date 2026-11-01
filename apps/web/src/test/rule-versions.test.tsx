import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App } from 'antd'
import { RuleVersionPanel } from '../components/RuleVersionPanel'
import { api, ApiError } from '../api/client'
vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => { vi.clearAllMocks() })
function open() { render(<App><RuleVersionPanel sources={[]} employees={[{ id: 7, name: '隔离员工' }]} /></App>) }
it('没有管理权限或读取失败时不开放保存、核对入口', async () => {
  vi.mocked(api.get).mockRejectedValue(new ApiError(403, { code: 'FORBIDDEN', message: '需要全公司考勤管理范围' }))
  open()
  expect(await screen.findByText('需要全公司考勤管理范围')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '保存核对版本' })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})
it('下一次核对失败时清除上次命中，不能保留成功假象', async () => {
  vi.mocked(api.get).mockResolvedValue([])
  vi.mocked(api.post).mockResolvedValueOnce({ selected: { id: 1, name: '人员规则', version: 1, effective_from: '2026-11-01', effective_to: '2026-12-31' }, message: '尚未实际计算', basis: '仅核对', reason: '命中' }).mockRejectedValueOnce(new Error('规则引用损坏'))
  open()
  fireEvent.mouseDown(await screen.findByRole('combobox', { name: '核对员工' }))
  fireEvent.click(await screen.findByText('隔离员工'))
  fireEvent.click(screen.getByRole('button', { name: '核对选用依据' }))
  expect(await screen.findByText(/人员规则，版本1/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '核对选用依据' }))
  await waitFor(() => expect(screen.queryByText(/人员规则，版本1/)).not.toBeInTheDocument())
  expect(await screen.findByText('规则引用损坏')).toBeInTheDocument()
}, 15000)
