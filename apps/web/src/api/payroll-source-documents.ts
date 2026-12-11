import { api, ApiError } from './client'

export interface DocumentReceipt { document_id: string; idempotent: boolean; status: 'SCOPE_IDENTIFIED' | 'NEEDS_REVIEW'; message: string; payroll_integration: false; rows_available: boolean; original_available: boolean }
export interface DocumentList { items: DocumentReceipt[]; page: number; next_page: number | null }
export interface DocumentCell { coordinate: string; kind: 'text' | 'formula_text' | 'number' | 'boolean' | 'date' | 'datetime' | 'time' | 'duration'; value: string | boolean | null }
export interface DocumentRows { document_id: string; sheet_index: number; start_row: number; end_row: number; rows: { row: number; complete: boolean; cells: DocumentCell[] }[]; partial: boolean; message: string; payroll_integration: false }
export const DOCUMENT_BYTES = 20 * 1024 * 1024
const base = '/v1/payroll/source-documents'
export const documentId = (value: string) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
export const documentError = (message = '本次结果没有显示完整，请重试。', code = 'PAYROLL_DOCUMENT_RESPONSE_INCOMPLETE') => new ApiError(409, { code, message })
function receipt(r: DocumentReceipt, expected?: string): DocumentReceipt {
  if (!r || typeof r.document_id !== 'string' || !documentId(r.document_id) || (expected && r.document_id.toLowerCase() !== expected.toLowerCase())
    || typeof r.idempotent !== 'boolean' || !['SCOPE_IDENTIFIED', 'NEEDS_REVIEW'].includes(r.status) || typeof r.message !== 'string' || !r.message.trim()
    || r.payroll_integration !== false || typeof r.rows_available !== 'boolean' || typeof r.original_available !== 'boolean') throw documentError()
  return { document_id: r.document_id, idempotent: r.idempotent, status: r.status, message: r.message,
    payroll_integration: false, rows_available: r.rows_available, original_available: r.original_available }
}
export async function listDocuments(page = 1): Promise<DocumentList> {
  const r = await api.get<DocumentList>(`${base}?page=${page}&page_size=5`)
  if (!r || r.page !== page || !Array.isArray(r.items) || r.items.length > 5 || (r.next_page !== null && r.next_page !== page + 1)) throw documentError()
  const items = r.items.map(v => receipt(v))
  if (new Set(items.map(v => v.document_id.toLowerCase())).size !== items.length) throw documentError()
  return { items, page, next_page: r.next_page }
}
export async function readDocument(id: string) {
  if (!documentId(id)) throw documentError('请输入完整的保管编号。')
  return receipt(await api.get<DocumentReceipt>(`${base}/${id}`), id)
}
export async function registerDocument(file: File, key: string) {
  if (!file.size || file.size >= DOCUMENT_BYTES) throw documentError('请选择有内容且小于20MB的原工资文件。', 'PAYROLL_DOCUMENT_FILE_INVALID')
  if (!/\.(csv|xlsx|xls)$/i.test(file.name)) throw documentError('请选择CSV或Excel（xlsx、xls）原工资文件。', 'PAYROLL_DOCUMENT_FILE_INVALID')
  if (!documentId(key)) throw documentError('本次登记编号未准备好，请重新选择文件。', 'PAYROLL_DOCUMENT_FILE_INVALID')
  const form = new FormData(); form.append('file', file); form.append('request_key', key)
  try {
    return receipt(await api.upload<DocumentReceipt>(base, form))
  } catch (error) {
    if (error instanceof ApiError && !['INCOMPLETE_RESPONSE', 'PAYROLL_DOCUMENT_RESPONSE_INCOMPLETE'].includes(error.code)) throw error
    throw documentError('暂时无法确认登记结果。请点击“重试本次登记”，系统会查找这次登记结果。')
  }
}
export async function readDocumentRows(id: string, sheet: number, start: number, end: number): Promise<DocumentRows> {
  if (!documentId(id) || ![sheet, start, end].every(Number.isSafeInteger) || sheet < 0 || start < 1 || end < start || end - start >= 500) throw documentError('请填写正确的表格序号和行号，一次最多查看500行。', 'PAYROLL_DOCUMENT_RANGE_INVALID')
  const r = await api.get<DocumentRows>(`${base}/${id}/rows?sheet_index=${sheet}&start_row=${start}&end_row=${end}`)
  if (!r || typeof r.document_id !== 'string' || r.document_id.toLowerCase() !== id.toLowerCase() || r.sheet_index !== sheet || r.start_row !== start || r.end_row !== end
    || r.payroll_integration !== false || typeof r.partial !== 'boolean' || typeof r.message !== 'string' || !r.message.trim() || !Array.isArray(r.rows) || r.rows.length > end - start + 1) throw documentError()
  const seen = new Set<number>()
  const rows = r.rows.map(row => {
    if (!row || !Number.isSafeInteger(row.row) || row.row < start || row.row > end || seen.has(row.row) || typeof row.complete !== 'boolean' || !Array.isArray(row.cells)) throw documentError()
    seen.add(row.row)
    const positions = new Set<string>()
    const cells = row.cells.map(cell => {
      const match = typeof cell?.coordinate === 'string' ? /^([A-Z]{1,3})([1-9][0-9]*)$/.exec(cell.coordinate) : null
      if (!cell || !match || Number(match[2]) !== row.row || positions.has(cell.coordinate) || !['text', 'formula_text', 'number', 'boolean', 'date', 'datetime', 'time', 'duration'].includes(cell.kind)
        || (cell.value !== null && typeof cell.value !== 'string' && typeof cell.value !== 'boolean')
        || (cell.kind === 'boolean' ? typeof cell.value !== 'boolean' : typeof cell.value !== 'string')) throw documentError('所选内容暂时无法完整显示，请重新查看登记记录后再试。')
      positions.add(cell.coordinate)
      return { coordinate: cell.coordinate, kind: cell.kind, value: cell.value }
    })
    return { row: row.row, complete: row.complete, cells }
  })
  return { document_id: r.document_id, sheet_index: sheet, start_row: start, end_row: end, rows, partial: r.partial, message: r.message, payroll_integration: false }
}
export async function downloadDocument(id: string) {
  if (!documentId(id)) throw documentError('请输入完整的保管编号。')
  const r = await api.download(`${base}/${id}/download`)
  if (!r) throw documentError('文件暂时没能下载完整，请重新查看登记记录后再试。')
  const name = /^attachment;\s*filename="(payroll-source\.(?:csv|xlsx|xls))"$/i.exec(r.disposition)
  if (!(r.blob instanceof Blob) || !r.blob.size || r.blob.size > DOCUMENT_BYTES || r.contentType.split(';')[0].trim().toLowerCase() !== 'application/octet-stream' || !name) throw documentError('文件暂时没能下载完整，请重新查看登记记录后再试。')
  return { blob: r.blob, filename: name[1] }
}
