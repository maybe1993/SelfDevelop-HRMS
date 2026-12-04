import { api } from './client'
import type { PrecheckResult } from './attendance'
import { sha256 } from 'js-sha256'

export type FileReport = PrecheckResult & { batch_no?: string }
export type ImportFile = {
  client_file_id: string
  state: 'uploading' | 'ready' | 'completed'
  total_rows: number
  received_chunks: number[]
  chunk_size: number
  report: FileReport | null
}
const base = '/v1/attendance/import/files'
export const largeFileApi = {
  open: (body: { client_file_id: string; file_sha256: string; mapping_sha256: string; total_rows: number; source_system: string }) =>
    api.post<ImportFile>(base, body),
  put: (id: string, number: number, rows: { row_number: number; record: Record<string, unknown> }[]) =>
    api.put<ImportFile>(base + '/' + id + '/chunks/' + number, { rows }),
  precheck: (id: string) => api.post<ImportFile>(base + '/' + id + '/precheck'),
  confirm: (id: string) => api.post<ImportFile>(base + '/' + id + '/confirm'),
  read: (id: string) => api.get<ImportFile>(base + '/' + id),
}

export function getFileIdentity(userId: number, fileHash: string, mapping: Record<string, string>, source = 'browser_csv') {
  const mappingHash = sha256(JSON.stringify(Object.entries(mapping).filter(([, value]) => value).sort(([a], [b]) => a.localeCompare(b, 'en'))))
  // 同一账号重选同一文件和列对应关系，可以找回原来那一次上传。
  const parts = ['hrms-attendance-csv-v1', userId, fileHash, mappingHash]
  if (source !== 'browser_csv') parts.push(source)
  const hex = sha256(JSON.stringify(parts))
  const variant = ((parseInt(hex[16], 16) & 3) | 8).toString(16)
  const id = [hex.slice(0, 8), hex.slice(8, 12), '8' + hex.slice(13, 16), variant + hex.slice(17, 20), hex.slice(20, 32)].join('-')
  return { client_file_id: id, file_sha256: fileHash, mapping_sha256: mappingHash, source_system: source }
}

export async function stageFile(
  identity: ReturnType<typeof getFileIdentity>, records: Record<string, unknown>[], lines: number[],
  active: () => boolean, progress: (received: number, total: number) => void,
): Promise<ImportFile> {
  const job = await largeFileApi.open({ ...identity, total_rows: records.length })
  if (job.client_file_id !== identity.client_file_id || job.total_rows !== records.length || job.chunk_size !== 1000 || lines.length !== records.length)
    throw new Error('文件进度与所选资料不一致，请重新选择文件核对。')
  if (job.state !== 'uploading') return job
  const total = Math.ceil(records.length / job.chunk_size)
  const received = new Set(job.received_chunks)
  progress(received.size, total)
  for (let part = 1; part <= total; part++) {
    if (!active()) throw new Error('导入页面已关闭。')
    if (received.has(part)) continue
    const start = (part - 1) * job.chunk_size
    const rows = records.slice(start, start + job.chunk_size).map((record, i) => ({ row_number: lines[start + i], record }))
    await largeFileApi.put(job.client_file_id, part, rows)
    received.add(part)
    if (active()) progress(received.size, total)
  }
  if (!active()) throw new Error('导入页面已关闭。')
  return largeFileApi.precheck(job.client_file_id)
}
