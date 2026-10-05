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
      headers: [], rows: [], malformed: [], empty: true,
      error: '文件为空或只有空行，请确认上传的是正确的 CSV 文件',
    }
  }

  const text = stripBom(input).replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  const table: string[][] = []
  let row: string[] = []
  let field = ''
  let inQuotes = false

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]

    if (inQuotes) {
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
      row.push(field)
      table.push(row)
      row = []
      field = ''
    } else {
      field += ch
    }
  }
  // 末尾没有换行时的最后一行
  if (field !== '' || row.length > 0) {
    row.push(field)
    table.push(row)
  }

  const cleaned = table.filter(
    (r) => !(r.length === 1 && r[0].trim() === '') && r.some((c) => c.trim() !== ''),
  )
  if (cleaned.length === 0) {
    return {
      headers: [], rows: [], malformed: [], empty: true,
      error: '文件中没有有效数据行（可能只有空行），请确认后重新上传',
    }
  }

  const headers = cleaned[0].map((h) => h.trim())
  if (headers.length === 0 || headers.every((h) => h === '')) {
    return {
      headers: [], rows: [], malformed: [], empty: true,
      error: '未能识别表头，请确认第一行是列名',
    }
  }

  const rows: string[][] = []
  const malformed: number[] = []
  for (let i = 1; i < cleaned.length; i += 1) {
    if (cleaned[i].length !== headers.length) {
      // 列数不符：记录下来，让用户在预校验阶段看到，而不是静默丢数据
      malformed.push(i - 1)
    }
    // 补齐或截断，保证每行列数一致
    const normalized = [...cleaned[i]]
    while (normalized.length < headers.length) normalized.push('')
    rows.push(normalized.slice(0, headers.length))
  }

  return { headers, rows, malformed, empty: rows.length === 0 }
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
