import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ContractAttachments } from '../components/ContractAttachments'
import { api } from '../api/client'

configure({ asyncUtilTimeout: 60000 })
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })
const file = { id: 'a70e57d9-9f18-406c-a700-50130d79c999', filename: '合成签署文件.pdf', size_bytes: 3 }

it('员工只从本人合同打开原件，下载失败后可重试', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [file] })
  const download = vi.spyOn(api, 'download').mockRejectedValueOnce(new Error('请稍后重试。'))
    .mockResolvedValue({ blob: new Blob(['abc']), contentType: 'application/pdf', disposition: 'attachment' })
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:sample', revokeObjectURL: vi.fn() })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  render(<ContractAttachments self contractId={3} contractNo="TEST-03" />)
  expect(get).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: '查看合同原件' }))
  await screen.findByText(file.filename)
  expect(get).toHaveBeenCalledWith('/v1/my/contracts/3/attachments')
  expect(screen.queryByLabelText(/上传已签署/)).not.toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: /下\s*载/ }))
  await screen.findByText('请稍后重试。')
  fireEvent.click(screen.getByRole('button', { name: /下\s*载/ }))
  await waitFor(() => expect(click).toHaveBeenCalledOnce())
  expect(download).toHaveBeenCalledWith('/v1/my/contracts/3/attachments/' + file.id + '/download')
})
