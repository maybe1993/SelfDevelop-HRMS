import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { SalaryRateExplanation } from '../components/SalaryRateExplanation'

afterEach(cleanup)

it('只有一档月薪时也能核对首末月按 21.75 天扣缺勤', () => {
  const value = { segments: [], attendance_proration: 'by_effective_date' }
  const view = render(<SalaryRateExplanation value={value} />)
  expect(screen.getByRole('heading', {name:'固定工资怎样核算缺勤'})).toBeInTheDocument()
  expect(screen.getByText(/除以 21.75，乘以缺勤天数扣款/)).toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  view.rerender(<SalaryRateExplanation value={value} visible={false} />)
  expect(screen.queryByText(/缺勤当天的月薪/)).not.toBeInTheDocument()
})
