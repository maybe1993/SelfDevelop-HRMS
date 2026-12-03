import { afterEach, expect, it, vi } from 'vitest'
import { getFileIdentity, largeFileApi, stageFile, type ImportFile } from '../api/attendance-files'

const hash = '1'.repeat(64)
const id = getFileIdentity(1, hash, { employee_no: '工号', work_date: '日期' })
const job: ImportFile = { client_file_id: id.client_file_id, state: 'uploading', total_rows: 5001,
  chunk_size: 1000, received_chunks: [1, 2, 3, 4], report: null }
afterEach(() => vi.restoreAllMocks())

it('同一文件重新选择能继续，另一账号或改变列对应关系会使用另一份导入单', () => {
  expect(getFileIdentity(1, hash, { work_date: '日期', employee_no: '工号' })).toEqual(id)
  expect(getFileIdentity(2, hash, { employee_no: '工号', work_date: '日期' }).client_file_id).not.toBe(id.client_file_id)
  expect(getFileIdentity(1, hash, { employee_no: '工号' }).client_file_id).not.toBe(id.client_file_id)
})

it('重选文件跳过已收段，末段错误仍可对应原行，整份只做一次导入前检查', async () => {
  vi.spyOn(largeFileApi, 'open').mockResolvedValue(job)
  const put = vi.spyOn(largeFileApi, 'put').mockResolvedValue(job)
  const ready = { ...job, state: 'ready' as const }
  const check = vi.spyOn(largeFileApi, 'precheck').mockResolvedValue(ready)
  const confirm = vi.spyOn(largeFileApi, 'confirm')
  const records = Array.from({ length: 5001 }, (_, i) => ({ external_id: String(i) }))
  const lines = records.map((_, i) => i + 4)
  expect(await stageFile(id, records, lines, () => true, () => {})).toEqual(ready)
  expect(put.mock.calls.map(([, part]) => part)).toEqual([5, 6])
  expect(put.mock.calls[1][2]).toEqual([{ row_number: 5004, record: { external_id: '5000' } }])
  expect(check).toHaveBeenCalledTimes(1)
  expect(confirm).not.toHaveBeenCalled()
})
