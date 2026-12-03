import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MyAttendanceLockNotice } from '../components/MyAttendanceLockNotice'

describe('员工本人期间锁定提示', () => {
  it('展示完整跨月日期并说明跨夜和联系 HR 的处理方式', () => {
    render(<MyAttendanceLockNotice periods={[{ start_date: '2026-10-31', end_date: '2026-11-02' }]} />)
    expect(screen.getByText('2026-10-31 至 2026-11-02')).toBeInTheDocument()
    expect(screen.getByText(/跨夜记录可能影响相邻日期/)).toHaveTextContent('请联系考勤管理员核对')
  })
  it('解锁刷新后移除旧提示，缺少字段时不宣称全部未锁定', () => {
    const view = render(<MyAttendanceLockNotice periods={[{ start_date: '2026-11-06', end_date: '2026-11-06' }]} />)
    expect(screen.getByText('你有已锁定的考勤日期')).toBeInTheDocument()
    view.rerender(<MyAttendanceLockNotice periods={[]} />)
    expect(screen.queryByText('你有已锁定的考勤日期')).not.toBeInTheDocument()
    view.rerender(<MyAttendanceLockNotice />)
    expect(view.container).toBeEmptyDOMElement()
  })
})
