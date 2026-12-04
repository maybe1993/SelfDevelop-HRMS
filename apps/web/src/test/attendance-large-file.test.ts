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

it('同一文件按来源找回自己的回执，原始打卡日期、时间与偏移完整交给预查', async () => {
  const mapping = {source_time:'设备时间', work_date:'排班日期'}
  const first = getFileIdentity(1, hash, mapping, 'ny-office')
  const second = getFileIdentity(1, hash, mapping, 'bj-office')
  expect(first.client_file_id).not.toBe(second.client_file_id)
  expect(getFileIdentity(1, hash, mapping, 'browser_csv')).toEqual(getFileIdentity(1, hash, mapping))
  const openJob = {...job, client_file_id:first.client_file_id, total_rows:1, received_chunks:[]}
  const open = vi.spyOn(largeFileApi, 'open').mockResolvedValue(openJob)
  const put = vi.spyOn(largeFileApi, 'put').mockResolvedValue(openJob)
  vi.spyOn(largeFileApi, 'precheck').mockResolvedValue({...openJob, state:'ready'})
  const record = {work_date:'2026-10-31', source_time:'2026-11-01T01:30:00-04:00'}
  await stageFile(first, [record], [3], () => true, () => {})
  expect(open).toHaveBeenCalledWith({...first, total_rows:1, source_system:'ny-office'})
  expect(put).toHaveBeenCalledWith(first.client_file_id, 1, [{row_number:3, record}])
})
