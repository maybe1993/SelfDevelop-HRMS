import { parseCsv } from './csv'
import { pieceworkInputError } from '../api/piecework'
import type { StaffOption } from './staff-options'
import type { PieceworkEntry, PieceworkVersion } from '../api/piecework'

export const PIECEWORK_HEADERS = ['工号', '计件项目', '数量', '单位', '单价', '来源说明']
export function pieceworkImport(text: string, people: StaffOption[], latest: PieceworkVersion[]): PieceworkEntry[] {
  const parsed = parseCsv(text)
  if (parsed.error || parsed.empty) throw pieceworkInputError(parsed.error || '文件没有计件明细，请核对后重新选择。')
  if (parsed.malformed.length) throw pieceworkInputError('文件有列数不完整的行，本批未读取，请先补齐。')
  if (parsed.headers.length !== PIECEWORK_HEADERS.length || !PIECEWORK_HEADERS.every((h, i) => parsed.headers[i] === h)) {
    throw pieceworkInputError('请使用计件模板，保留工号、计件项目、数量、单位、单价、来源说明这六列及顺序。')
  }
  if (parsed.rows.length > 2000) throw pieceworkInputError('单批最多2000条计件明细，请分批导入。')
  const byNo = new Map(people.map(p => [p.employee_no, p.id]))
  if (byNo.size !== people.length) throw pieceworkInputError('人员名单存在重复工号，请先联系HR核对。')
  const entries = new Map<number, PieceworkEntry>()
  for (let n = 0; n < parsed.rows.length; n++) {
    const [employeeNo, project, quantity, unit, price, source] = parsed.rows[n]!.map(s => s.trim())
    const id = byNo.get(employeeNo!)
    if (id === undefined) throw pieceworkInputError(`第${n+2}行的工号不在可管理名单中，请核对；本批未读取。`)
    if (!project || !unit || !source) throw pieceworkInputError(`第${n+2}行需填写项目、单位和来源说明。`)
    if (!/^\d+(?:\.\d{1,4})?$/.test(quantity!) || !/^\d+(?:\.\d{1,4})?$/.test(price!)) {
      throw pieceworkInputError(`第${n+2}行的数量和单价须不小于0，最多4位小数；请去掉千分位逗号。`)
    }
    if (!entries.has(id)) entries.set(id, { employee_id: id, expected_version_id: latest.find(v => v.employee_id === id)?.id ?? null, lines: [] })
    const entry = entries.get(id)!
    entry.lines.push({ project, quantity: quantity!, unit, unit_price: price!, source })
    if (entry.lines.length > 200) throw pieceworkInputError('每位员工每批最多200条计件明细，请先核对文件。')
  }
  if (entries.size > 200) throw pieceworkInputError('单批最多200位员工，请分批导入。')
  return [...entries.values()]
}
