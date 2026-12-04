import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { GroupTimezoneSelect } from '../components/GroupTimezoneSelect'
import { api } from '../api/client'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('旧分组保留固定时差，HR 可选实行夏令时的城市', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ regions: ['Asia/Shanghai', 'America/New_York'] })
  const change = vi.fn()
  render(<GroupTimezoneSelect value="UTC-5" onChange={change} />)
  expect(screen.getByText('固定时差 UTC-5')).toBeInTheDocument()
  fireEvent.mouseDown(screen.getByRole('combobox').closest('.ant-select')!.querySelector('.ant-select-selector')!)
  const city = await screen.findByText('纽约（America/New_York）', {selector:'.ant-select-item-option-content'})
  expect(change).not.toHaveBeenCalled()
  fireEvent.click(city)
  expect(change).toHaveBeenCalledWith('America/New_York', expect.anything())
})

it('地区加载失败时保留原选项，重试成功也不会自行改值', async () => {
  const get = vi.spyOn(api, 'get').mockRejectedValueOnce(new Error()).mockResolvedValue({regions:['Europe/Paris']})
  const change = vi.fn()
  render(<GroupTimezoneSelect value="Europe/Paris" onChange={change} />)
  fireEvent.click(await screen.findByRole('button', {name:'重新读取'}))
  await waitFor(() => expect(get).toHaveBeenCalledTimes(2))
  expect(screen.getByText('巴黎（Europe/Paris）')).toBeInTheDocument()
  expect(change).not.toHaveBeenCalled()
})
