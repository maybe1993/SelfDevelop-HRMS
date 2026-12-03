import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api, type CurrentUser } from '../api/client'
import PerformancePage, { parseScores } from '../pages/PerformancePage'

configure({ asyncUtilTimeout: 90000 })
const period = { id: 5, name: '年度考核', start_date: '2026-01-01', end_date: '2026-12-31',
  training: 20, completion: 50, exams: 30, hours: 20 }
const row = { employee_no: '001', name: '演示员工', assigned: 0, version: 1, status: 'excluded',
  other_score: 85, overall_score: 85, training_score: null, rates: {completion: null, exams: null, hours: null} }
const user = (permissions: string[]): CurrentUser => ({ user_id: 5, employee_id: 8, username: '演示负责人', roles: [], permissions })
afterEach(() => vi.restoreAllMocks())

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
