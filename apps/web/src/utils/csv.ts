/**
 * CSV 解析（浏览器端）。
 *
 * 易用性要点（这些都是实际会踩的坑）：
 * 1. UTF-8 BOM：Excel 导出的中文 CSV 常带 BOM，不处理会导致首列名变成 "﻿工号"
 * 2. 引号包裹的字段与字段内逗号/换行
 * 3. 中文列名不做任何转换，保持原样传给后端映射
 * 4. 空行跳过；列数不足的行标出来而不是静默丢弃
 */

export interface ParsedCsv {
  headers: string[]
  rows: string[][]
  /** 每条数据在原 CSV 中开始的行号，表头和空行也占行。 */
  sourceLines: number[]
  /** 有列数异常的行（0 基索引） */
  malformed: number[]
  empty: boolean
  error?: string
}

export function stripBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text
}

/** 解析 RFC4180 风格 CSV。 */
export function parseCsv(input: string): ParsedCsv {
  // 空内容必须给出**可读原因**，否则前端只能弹"未知错误"
  if (!input || !input.trim()) {
    return {
      headers: [], rows: [], sourceLines: [], malformed: [], empty: true,
      error: '文件为空或只有空行，请确认上传的是正确的 CSV 文件',
    }
  }

  const text = stripBom(input).replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  const result: ParsedCsv = { headers: [], rows: [], sourceLines: [], malformed: [], empty: true }
  let row: string[] = []
  let field = ''
  let inQuotes = false
  let line = 1
  let recordStart = 1

  function finishRow() {
    row.push(field)
    if (row.some(cell => cell.trim() !== '')) {
      if (result.headers.length === 0) {
        result.headers = row.map(cell => cell.trim())
      } else {
        if (row.length !== result.headers.length) result.malformed.push(result.rows.length)
        while (row.length < result.headers.length) row.push('')
        row.length = result.headers.length
        result.rows.push(row)
        result.sourceLines.push(recordStart)
      }
    }
    field = ''
    row = []
  }

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]

    if (inQuotes) {
      if (ch === '\n') line++
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"' // 转义的双引号
          i += 1
        } else {
          inQuotes = false
        }
      } else {
        field += ch
      }
      continue
    }

    if (ch === '"') {
      inQuotes = true
    } else if (ch === ',') {
      row.push(field)
      field = ''
    } else if (ch === '\n') {
      finishRow()
      recordStart = ++line
    } else {
      field += ch
    }
  }
  // 末尾没有换行时的最后一行
  if (field !== '' || row.length > 0) {
    finishRow()
  }

  if (result.headers.length === 0) result.error = '文件中没有有效数据行（可能只有空行），请确认后重新上传'
  result.empty = result.rows.length === 0
  return result
}

/** 解析日期字符串，返回 YYYY-MM-DD。无法识别时返回原值（交给后端报错，错误更准确）。 */
export function normalizeDate(value: string): string {
  const v = value.trim()
  if (/^\d{4}-\d{1,2}-\d{1,2}$/.test(v)) {
    const [, m, d] = v.split('-')
    return `${v.split('-')[0]}-${m.padStart(2, '0')}-${d.padStart(2, '0')}`
  }
  if (/^\d{4}\/\d{1,2}\/\d{1,2}$/.test(v)) {
    const [y, m, d] = v.split('/')
    return `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}`
  }
  if (/^\d{8}$/.test(v)) {
    return `${v.slice(0, 4)}-${v.slice(4, 6)}-${v.slice(6, 8)}`
  }
  return v
}

/** records → 二维数组，供错误下载使用。 */
export function toCsv(headers: string[], rows: (string | number)[][]): string {
  const escape = (v: string | number): string => {
    const s = String(v ?? '')
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  return [headers.join(','), ...rows.map((r) => r.map(escape).join(','))].join('\n')
}
