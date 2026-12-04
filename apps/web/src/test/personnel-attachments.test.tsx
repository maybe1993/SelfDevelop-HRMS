import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { PersonnelAttachments } from '../components/PersonnelAttachments'
import { api } from '../api/client'

configure({ asyncUtilTimeout: 60000 })
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })
const doc = { id: '6b0699c9-0043-4e82-85fe-6d2bf1584074', filename: '本人可查看材料.pdf', size_bytes: 3 }

it('员工从本人接口获取文件名和下载入口，页面没有上传选项', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [doc] })
  const download = vi.spyOn(api, 'download').mockResolvedValue({ blob: new Blob(['abc']), contentType: 'application/pdf', disposition: 'attachment' })
  const revoke = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:sample', revokeObjectURL: revoke })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  render(<PersonnelAttachments />)
  expect(get).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: '我的档案附件' }))
  await screen.findByText(doc.filename)
  expect(get).toHaveBeenCalledWith('/v1/my/personnel-attachments')
  expect(screen.queryByLabelText('选择人事档案附件')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /下\s*载/ }))
  await waitFor(() => expect(click).toHaveBeenCalledOnce())
  expect(download).toHaveBeenCalledWith('/v1/my/personnel-attachments/' + doc.id + '/download')
  await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:sample'))
})

it('HR 逐份确认可见范围，上传下一份时恢复私有', async () => {
  const first = { ...doc, visible_to_employee: false, filename: '仅 HR 核对.pdf' }
  const second = { ...doc, visible_to_employee: true, id: 'c77e2de5-423b-411b-84fe-38449e81d270' }
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ items: [] }).mockResolvedValueOnce({ items: [first] })
    .mockResolvedValue({ items: [first, second] })
  const save = vi.spyOn(api, 'upload').mockResolvedValueOnce(first).mockResolvedValueOnce(second)
  render(<PersonnelAttachments employeeId={9} allowUpload />)
  fireEvent.click(screen.getByRole('button', { name: '人事档案附件' }))
  await screen.findByText('尚未上传人事档案附件')
  expect(get).toHaveBeenCalledWith('/v1/hr/employees/9/attachments')
  const chooser = screen.getByLabelText('选择人事档案附件')
  const share = screen.getByRole('checkbox', { name: '允许员工本人查看和下载这份附件' })
  fireEvent.change(chooser, { target: { files: [new File(['abc'],first.filename)] } })
  expect(share).not.toBeChecked()
  fireEvent.click(screen.getByRole('button', { name: /保存附件/ }))
  await screen.findByText('仅授权 HR 可查看')
  expect(save.mock.calls[0][1].get('visible_to_employee')).toBe('false')
  fireEvent.change(chooser, { target: { files: [new File(['abc'],second.filename)] } })
  fireEvent.click(share)
  expect(share).toBeChecked()
  fireEvent.click(screen.getByRole('button', { name: /保存附件/ }))
  await screen.findByText('员工本人可查看')
  expect(save.mock.calls[1][1].get('visible_to_employee')).toBe('true')
  fireEvent.change(chooser, { target: { files: [new File(['abc'],'下一份.pdf')] } })
  expect(share).not.toBeChecked()
})
