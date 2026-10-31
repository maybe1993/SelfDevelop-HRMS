import { describe, expect, it, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { AttendanceCapabilityNotice } from '../components/AttendanceCapabilityNotice'
import { api } from '../api/client'
vi.mock('../api/client', () => ({ api: { get: vi.fn() } }))
const data = { version: 1, items: [
  { key: 'calendar', name: '工作日历', status: 'storage_only', label: '仅保存设置', detail: '服务器说明：还需明确排班' },
  { key: 'shift', name: '班次', status: 'partial', label: '部分参与计算', detail: '服务器说明：请核对未支持的班次' },
] }
beforeEach(() => { vi.clearAllMocks() })
describe('考勤实际能力提示', () => {
  it('采用服务器说明，切换分类不会继续显示前一项能力', async () => {
    vi.mocked(api.get).mockResolvedValue(data)
    const view = render(<AttendanceCapabilityNotice capabilityKey="calendar" />)
    expect(await screen.findByText('服务器说明：还需明确排班')).toBeInTheDocument()
    view.rerender(<AttendanceCapabilityNotice capabilityKey="shift" />)
    expect(await screen.findByText('服务器说明：请核对未支持的班次')).toBeInTheDocument()
    expect(screen.queryByText('工作日历：仅保存设置')).not.toBeInTheDocument()
  })
  it.each([{ version: 2, items: data.items }, { version: 1, items: [] }, { version: 1, items: [{ key: 'calendar', status: 'complete' }] }])('说明缺失或版本异常时不能宣称已生效', async value => {
    vi.mocked(api.get).mockResolvedValue(value)
    render(<AttendanceCapabilityNotice capabilityKey="calendar" />)
    expect(await screen.findByText('暂时无法确认这项设置的使用情况')).toBeInTheDocument()
    expect(screen.queryByText('工作日历：仅保存设置')).not.toBeInTheDocument()
  })
  it('读取失败后可重新读取，不保留成功假象', async () => {
    vi.mocked(api.get).mockRejectedValueOnce(new Error('network')).mockResolvedValueOnce(data)
    render(<AttendanceCapabilityNotice capabilityKey="calendar" />)
    expect(await screen.findByText('暂时无法确认这项设置的使用情况')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新读取' }))
    expect(await screen.findByText('服务器说明：还需明确排班')).toBeInTheDocument()
    expect(screen.queryByText('暂时无法确认这项设置的使用情况')).not.toBeInTheDocument()
  })
})
