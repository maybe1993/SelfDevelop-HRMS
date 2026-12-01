import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { ApprovalContent } from '../components/ApprovalContent'
import type { TodoItem } from '../api/portal'

const row = (form: Record<string, unknown>): TodoItem => ({ node_id: 1, instance_id: 2, business_type: 'training', node_name: '培训审批',
  applicant_id: 3, submitted_at: null, form })
afterEach(cleanup)
it('新培训审批显示后台核对的计划名称，不再把正常新单说成只有编号', () => {
  render(<ApprovalContent item={row({ training_plan_id: 18, training_plan_name: '安全培训十二月班' })} />)
  expect(screen.getByText('所选培训计划')).toBeInTheDocument(); expect(screen.getByText('安全培训十二月班')).toBeInTheDocument()
  expect(screen.queryByText(/原单只记录了编号/)).not.toBeInTheDocument()
})
it('原单确实没有核对名称时保留原提示，不从当前目录猜名字', () => {
  render(<ApprovalContent item={row({ training_plan_id: 18 })} />)
  expect(screen.getByText(/原单只记录了编号/)).toBeInTheDocument()
  expect(screen.queryByText('安全培训十二月班')).not.toBeInTheDocument()
})
it('名称按权限隐藏时显示隐藏值，不误提示旧单缺少名称', () => {
  render(<ApprovalContent item={row({ training_plan_id: '***', training_plan_name: '***' })} />)
  expect(screen.getByText('***')).toBeInTheDocument(); expect(screen.queryByText(/原单只记录了编号/)).not.toBeInTheDocument()
})
