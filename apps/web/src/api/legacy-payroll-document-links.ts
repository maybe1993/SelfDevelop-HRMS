import { api, ApiError } from './client'
import { documentId } from './payroll-source-documents'

export const LINK_AMOUNTS = { gross_income: '应发工资', net_paid: '实发工资', income_tax: '个人所得税', si_employee: '个人社保', hf_employee: '个人公积金' } as const
export type LinkAmountKey = keyof typeof LINK_AMOUNTS
export interface DocumentAnchor { sheet_index: number; row: number; employee_number_kind: 'original' | 'system'; employee_number_coordinate: string; period_coordinate: string }
export interface DocumentPositions { wage: DocumentAnchor & { amounts: Record<LinkAmountKey, { coordinate: string; label_coordinate: string }> }; items: (DocumentAnchor & {
  item_key: string; original_item_id: string; identity_kind: 'label' | 'original_item_id'; identity_coordinate: string; amount_coordinate: string
})[] }
export interface WageDocumentLink { id: number; version: number; digest: string; previous_digest: string | null; document_id: string; positions: DocumentPositions | null;
  created_by: number; created_at: string; reason: string; integrity_verified: boolean; current_for_review: boolean; status: 'LINKED' | 'HISTORY' | 'NEEDS_REVIEW'; message: string }
export interface LegacyDocumentWage { wage_id: number; wage_version_id: number; source_version: number; source_digest: string; period: string; source_system: string; original_wage_key: string;
  source_current: boolean; source_complete: boolean; amounts: Record<LinkAmountKey, string> | null;
  income_items: { item_key: string; original_item_id: string; label: string; purpose: string; amount: string }[]; no_annual_income: boolean | null;
  expected_previous_digest: string | null; can_link: boolean; status: 'UNLINKED' | 'LINKED' | 'HISTORY' | 'NEEDS_REVIEW'; message: string; links: WageDocumentLink[] }
export interface LegacyDocumentLinks { employee_id: number; year: number; month: number | null; can_link: boolean; can_register_originals: boolean;
  page: number; page_size: number; total: number; items: LegacyDocumentWage[]; payroll_integration: false; message: string }
export interface SaveWageDocumentLink { wage_version_id: number; expected_wage_digest: string; document_id: string; positions: DocumentPositions;
  request_key: string; reason: string; expected_previous_digest: string | null }
export const linkError = (message = '原工资和原件位置没有显示完整，请重新读取后再试。', code = 'LEGACY_DOCUMENT_LINK_RESPONSE_INCOMPLETE') => new ApiError(409, { code, message })
const id = (v: unknown) => Number.isSafeInteger(v) && Number(v) > 0
const text = (v: unknown): v is string => typeof v === 'string' && !!v.trim()
const digest = (v: unknown) => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v)
const previous = (v: unknown) => v === null || digest(v)
const coordinate = (v: unknown): v is string => typeof v === 'string' && /^[A-Z]{1,3}[1-9][0-9]{0,6}$/.test(v)
const money = (v: unknown) => typeof v === 'string' && /^-?\d+(?:\.\d{1,4})?$/.test(v)
const keys = Object.keys(LINK_AMOUNTS) as LinkAmountKey[]
function anchor(v: DocumentAnchor) {
  if (!v || !Number.isSafeInteger(v.sheet_index) || v.sheet_index < 0 || !id(v.row) || !['original', 'system'].includes(v.employee_number_kind)
    || !coordinate(v.employee_number_coordinate) || !coordinate(v.period_coordinate)
    || Number(v.employee_number_coordinate.replace(/^[A-Z]+/, '')) !== v.row) throw linkError('请填写正确的工作表、行号、工号格和月份格。')
  return { sheet_index: v.sheet_index, row: v.row, employee_number_kind: v.employee_number_kind,
    employee_number_coordinate: v.employee_number_coordinate, period_coordinate: v.period_coordinate }
}
export function checkedPositions(v: DocumentPositions): DocumentPositions {
  if (!v || !v.wage?.amounts || !Array.isArray(v.items) || v.items.length > 1000) throw linkError()
  const wage = anchor(v.wage), amounts = {} as DocumentPositions['wage']['amounts']
  for (const key of keys) {
    const cell = v.wage.amounts[key]
    if (!cell || !coordinate(cell.coordinate) || !coordinate(cell.label_coordinate)
      || Number(cell.coordinate.replace(/^[A-Z]+/, '')) !== wage.row) throw linkError(`请填写${LINK_AMOUNTS[key]}的金额格和栏目标题格。`)
    amounts[key] = { coordinate: cell.coordinate, label_coordinate: cell.label_coordinate }
  }
  const seen = new Set<string>()
  const items = v.items.map(item => {
    const location = anchor(item)
    if (!text(item.item_key) || !text(item.original_item_id) || seen.has(item.item_key) || !['label', 'original_item_id'].includes(item.identity_kind)
      || !coordinate(item.identity_coordinate) || !coordinate(item.amount_coordinate)
      || Number(item.amount_coordinate.replace(/^[A-Z]+/, '')) !== item.row) throw linkError('请逐项补齐原收入项目的位置，不要遗漏或重复。')
    seen.add(item.item_key)
    return { ...location, item_key: item.item_key, original_item_id: item.original_item_id, identity_kind: item.identity_kind,
      identity_coordinate: item.identity_coordinate, amount_coordinate: item.amount_coordinate }
  })
  return { wage: { ...wage, amounts }, items }
}
function link(v: WageDocumentLink): WageDocumentLink {
  if (!v || !id(v.id) || !id(v.version) || !digest(v.digest) || !previous(v.previous_digest) || typeof v.document_id !== 'string' || !documentId(v.document_id)
    || !id(v.created_by) || !text(v.created_at) || Number.isNaN(Date.parse(v.created_at)) || !text(v.reason)
    || typeof v.integrity_verified !== 'boolean' || typeof v.current_for_review !== 'boolean'
    || !['LINKED', 'HISTORY', 'NEEDS_REVIEW'].includes(v.status) || !text(v.message)) throw linkError()
  return { id: v.id, version: v.version, digest: v.digest, previous_digest: v.previous_digest, document_id: v.document_id,
    positions: v.integrity_verified ? checkedPositions(v.positions!) : null, created_by: v.created_by, created_at: v.created_at,
    reason: v.reason, integrity_verified: v.integrity_verified, current_for_review: v.current_for_review, status: v.status, message: v.message }
}
const base = (employee: number) => `/v1/hr/employees/${employee}/legacy-payroll-document-links`
export async function loadLegacyDocumentLinks(employee: number, year: number, month: number | null, page = 1): Promise<LegacyDocumentLinks> {
  const r = await api.get<LegacyDocumentLinks>(`${base(employee)}?year=${year}${month === null ? '' : `&month=${month}`}&page=${page}&page_size=20`)
  if (!r || r.employee_id !== employee || r.year !== year || r.month !== month || r.page !== page || r.page_size !== 20
    || !Number.isSafeInteger(r.total) || r.total < 0 || !Array.isArray(r.items) || r.items.length > 20
    || typeof r.can_link !== 'boolean' || typeof r.can_register_originals !== 'boolean' || r.payroll_integration !== false || !text(r.message)) throw linkError()
  const items = r.items.map(w => {
    if (!w || !id(w.wage_id) || !id(w.wage_version_id) || !id(w.source_version) || !digest(w.source_digest)
      || typeof w.period !== 'string' || !new RegExp(`^${year}-(0[1-9]|1[0-2])$`).test(w.period) || (month !== null && Number(w.period.slice(5)) !== month)
      || !text(w.source_system) || !text(w.original_wage_key) || typeof w.source_current !== 'boolean' || typeof w.source_complete !== 'boolean'
      || (w.amounts !== null && (!w.amounts || !keys.every(key => money(w.amounts![key]))))
      || !Array.isArray(w.income_items) || w.income_items.some(i => !i || !text(i.item_key) || !text(i.original_item_id) || !text(i.label) || !text(i.purpose) || !money(i.amount))
      || (w.no_annual_income !== null && typeof w.no_annual_income !== 'boolean') || !previous(w.expected_previous_digest)
      || typeof w.can_link !== 'boolean' || !['UNLINKED', 'LINKED', 'HISTORY', 'NEEDS_REVIEW'].includes(w.status) || !text(w.message) || !Array.isArray(w.links)
      || (w.can_link && (!w.source_complete || w.amounts === null))) throw linkError()
    if (new Set(w.income_items.map(i => i.item_key)).size !== w.income_items.length) throw linkError()
    return { ...w, links: w.links.map(link) }
  })
  if (new Set(items.map(w => w.wage_version_id)).size !== items.length) throw linkError()
  return { ...r, items }
}
export async function saveLegacyDocumentLink(employee: number, year: number, body: SaveWageDocumentLink) {
  if (!id(body.wage_version_id) || !digest(body.expected_wage_digest) || !documentId(body.document_id) || !previous(body.expected_previous_digest)
    || !text(body.reason) || body.reason.length > 500 || !text(body.request_key) || body.request_key.length > 128) throw linkError('请补齐原件保管编号、位置和本次登记说明。')
  try {
    const r = await api.post<{ id: number; idempotent: boolean; link: WageDocumentLink; payroll_integration: false; message: string }>(`${base(employee)}?year=${year}`, { ...body, positions: checkedPositions(body.positions) })
    if (!r || !id(r.id) || r.link?.id !== r.id || typeof r.idempotent !== 'boolean' || r.payroll_integration !== false || !text(r.message)) throw linkError()
    return { ...r, link: link(r.link) }
  } catch (error) { if (error instanceof ApiError) throw error; throw linkError() }
}
