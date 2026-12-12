import { parseCsv } from './csv'
import { ApiError } from '../api/client'
import { PIECEWORK_DECIMAL, isPieceworkDate, pieceworkApi, pieceworkDepartments, pieceworkInputError, pieceworkWorkTerms } from '../api/piecework'
import type { StaffOption } from './staff-options'
import type { PieceworkEntry, PieceworkLine, PieceworkLineInput, PieceworkPriceQuote, PieceworkVersion, ProductionOptions } from '../api/piecework'

const REQUIRED_HEADERS = ['工号', '计件项目', '数量', '单位', '来源说明']
export const PIECEWORK_HEADERS = ['工号', '计件项目', '数量', '单位', '实际工作部门', '生产月份', '本段工作开始日', '来源说明']
const ALLOWED_HEADERS = new Set([...PIECEWORK_HEADERS, '单价'])

interface CsvLine extends PieceworkLineInput { csvRow: number; department: string }
export interface QuotedCsvLine extends PieceworkLine {
  hasExplicitDepartment: boolean
  hasExplicitMonth: boolean
}

export function pieceworkImport(text: string, people: StaffOption[], latest: PieceworkVersion[]): PieceworkEntry<CsvLine>[] {
  const parsed = parseCsv(text)
  if (parsed.error || parsed.empty) throw pieceworkInputError(parsed.error || '文件没有计件明细，请核对后重新选择。')
  if (parsed.malformed.length) throw pieceworkInputError('文件有列数不完整的行，本批未读取，请先补齐。')
  const columns = new Map(parsed.headers.map((name, index) => [name, index]))
  if (columns.size !== parsed.headers.length || !parsed.headers.every(h => ALLOWED_HEADERS.has(h)) ||
      !REQUIRED_HEADERS.every(h => columns.has(h))) {
    throw pieceworkInputError('请使用计件模板，至少保留工号、计件项目、数量、单位和来源说明。')
  }
  if (parsed.rows.length > 2000) throw pieceworkInputError('单批最多2000条计件明细，请分批导入。')
  const byNo = new Map(people.map(p => [p.employee_no, p.id]))
  if (byNo.size !== people.length) throw pieceworkInputError('人员名单存在重复工号，请先联系HR核对。')
  const previous = new Map(latest.map(v => [v.employee_id, v.id]))
  const entries = new Map<number, PieceworkEntry<CsvLine>>()
  for (const [n, row] of parsed.rows.entries()) {
    const cell = (key: string) => (row[columns.get(key) ?? -1] ?? '').trim()
    const csvRow = n + 2
    const id = byNo.get(cell('工号'))
    const project = cell('计件项目'), quantity = cell('数量'), unit = cell('单位'), source = cell('来源说明')
    const unit_price = cell('单价'), production_month = cell('生产月份'), work_term = cell('本段工作开始日')
    if (id === undefined) throw pieceworkInputError(`第${csvRow}行的工号不在可管理名单中，请核对；本批未读取。`)
    if (!project || !unit || !source) throw pieceworkInputError(`第${csvRow}行需填写项目、单位和来源说明。`)
    if (!PIECEWORK_DECIMAL.test(quantity) || (unit_price && !PIECEWORK_DECIMAL.test(unit_price))) {
      throw pieceworkInputError(`第${csvRow}行的数量和单价须不小于0，最多4位小数；请去掉千分位逗号。`)
    }
    if (production_month && !/^\d{4}-(0[1-9]|1[0-2])$/.test(production_month)) {
      throw pieceworkInputError(`第${csvRow}行的生产月份须填写为 YYYY-MM，如 2026-11。`)
    }
    if (work_term && !isPieceworkDate(work_term)) {
      throw pieceworkInputError(`第${csvRow}行的本段工作开始日须为有效日期，格式为 YYYY-MM-DD。`)
    }
    if (!entries.has(id)) entries.set(id, { employee_id: id, expected_version_id: previous.get(id) ?? null, lines: [] })
    const entry = entries.get(id)!
    entry.lines.push({ project, quantity, unit, source, csvRow, department: cell('实际工作部门'),
      ...(unit_price ? { unit_price } : {}), ...(production_month ? { production_month } : {}), ...(work_term ? { work_term } : {}) })
    if (entry.lines.length > 200) throw pieceworkInputError('每位员工每批最多200条计件明细，请先核对文件。')
  }
  if (entries.size > 200) throw pieceworkInputError('单批最多200位员工，请分批导入。')
  return [...entries.values()]
}

function comparedDecimal(value: string) {
  const [whole, fraction = ''] = value.split('.')
  return (whole ?? '').replace(/^0+(?=\d)/, '') + '.' + fraction.padEnd(4, '0')
}

export function quoteLine(line: PieceworkLineInput, quote: PieceworkPriceQuote): PieceworkLine {
  return { project: line.project.trim(), quantity: line.quantity, unit: line.unit.trim(), source: line.source.trim(),
    department_id: quote.department_id, production_month: quote.production_month, price_id: quote.price_id,
    ...(quote.work_term ? { work_term: quote.work_term } : {}),
    unit_price: quote.unit_price, price_period: quote.effective_period, price_scope: quote.scope }
}

export function pricedLinePayload(line: PieceworkLine) {
  const { project, quantity, unit, source, department_id, production_month, work_term, price_id, unit_price } = line
  return { project, quantity, unit, source, department_id, production_month, ...(work_term ? { work_term } : {}), price_id, unit_price }
}

export function importedLinePayload(line: QuotedCsvLine) {
  const { department_id, production_month, ...payload } = pricedLinePayload(line)
  return { ...payload, ...(line.hasExplicitDepartment ? { department_id } : {}),
    ...(line.hasExplicitMonth ? { production_month } : {}) }
}

export async function quotePieceworkImport(entries: PieceworkEntry<CsvLine>[], period: string, isCurrent: () => boolean) {
  const options = new Map<string, Promise<ProductionOptions>>()
  const quotes = new Map<string, Promise<PieceworkPriceQuote>>()
  const result: PieceworkEntry<QuotedCsvLine>[] = entries.map(({ employee_id, expected_version_id }) =>
    ({ employee_id, expected_version_id, lines: [] }))
  const work = entries.flatMap((entry, index) => entry.lines.map(line => ({ line, entry, index })))

  function getOptions(employee: number, month?: string) {
    const key = JSON.stringify([employee, month])
    let request = options.get(key)
    if (!request) {
      request = pieceworkApi.priceOptions(employee, period, month)
      options.set(key, request)
    }
    return request
  }

  for (let start = 0; start < work.length; start += 8) {
    if (!isCurrent()) return []
    const resolved = await Promise.all(work.slice(start, start + 8).map(async ({ line, entry, index }) => {
      try {
        const employee_id = entry.employee_id
        const base = await getOptions(employee_id)
        const production_month = line.production_month || (base.production_months.length === 1 ? base.production_months[0] : undefined)
        if (!production_month || !base.production_months.includes(production_month)) {
          throw pieceworkInputError('请按原工资期明确填写 CSV 的“生产月份”列后重新导入。')
        }
        const available = base.production_months.length === 1 ? base : await getOptions(employee_id, production_month)
        const terms = pieceworkWorkTerms(available, production_month)
        const term = terms.find(t => t.start === line.work_term)
        if (terms.length && !term) {
          throw pieceworkInputError('这个生产月有多段任职。请在 CSV 的“本段工作开始日”列填写本行对应的工作开始日，可在录入页面查看可选日期。')
        }
        if (!terms.length && line.work_term) throw pieceworkInputError('这个生产月不需分段，请清空本行的“本段工作开始日”。')
        const departments = pieceworkDepartments(available, term)
        const matches = line.department ? departments.filter(d => d.name === line.department || String(d.id) === line.department) : departments
        if (matches.length !== 1) throw pieceworkInputError('请在 CSV 的“实际工作部门”列填写唯一可核对的部门名称或编号。')

        const input = { employee_id, period, production_month, department_id: matches[0]!.id, project: line.project, unit: line.unit, work_term: term?.start }
        const key = JSON.stringify(input)
        let request = quotes.get(key)
        if (!request) { request = pieceworkApi.quote(input); quotes.set(key, request) }
        const quote = await request
        if (line.unit_price && comparedDecimal(line.unit_price) !== comparedDecimal(quote.unit_price)) {
          throw pieceworkInputError('文件单价与系统单价不一致。请核对生效单价并更正文件。')
        }
        return { index, line: { ...quoteLine(line, quote), hasExplicitDepartment: !!line.department, hasExplicitMonth: !!line.production_month } }
      } catch (error) {
        if (!(error instanceof ApiError) || error.status < 400 || error.status >= 500 || error.status === 401) throw error
        throw pieceworkInputError(`第${line.csvRow}行：${error.message}`)
      }
    }))
    for (const { index, line } of resolved) result[index]!.lines.push(line)
  }
  return result
}
