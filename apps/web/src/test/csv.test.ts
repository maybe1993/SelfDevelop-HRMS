/**
 * CSV 解析测试。
 * 覆盖真实场景中会出问题的输入：BOM、引号、字段内逗号、列数不一致、空行。
 */
import { describe, it, expect } from 'vitest'
import { normalizeDate, parseCsv, stripBom, toCsv } from '../utils/csv'

describe('BOM 处理', () => {
  it('去除 UTF-8 BOM', () => {
    expect(stripBom('﻿工号,姓名')).toBe('工号,姓名')
  })

  it('Excel 导出的 BOM 文件能正确解析首列名', () => {
    // 这是最常见的坑：不处理 BOM 会导致首列名变成 "﻿工号" 而匹配不上
    const r = parseCsv('﻿rec_id,emp_no,date\nR1,E001,2026-10-05')
    expect(r.headers[0]).toBe('rec_id')
  })

  it('无 BOM 时不改动', () => {
    expect(stripBom('abc')).toBe('abc')
  })
})

describe('基础解析', () => {
  it('错误可以定位到原文件的实际行，包括空行和带换行的字段', () => {
    const parsed = parseCsv('\r\n工号,说明\r\n\r\n01,"第一行\r\n第二行"\r\n02,打卡')
    expect(parsed.sourceLines).toEqual([4, 6])
    expect(parsed.rows).toEqual([['01', '第一行\n第二行'], ['02', '打卡']])
  })
  it('解析表头与数据行', () => {
    const r = parseCsv('a,b,c\n1,2,3')
    expect(r.headers).toEqual(['a', 'b', 'c'])
    expect(r.rows).toEqual([['1', '2', '3']])
  })

  it('多行数据', () => {
    const r = parseCsv('a,b\n1,2\n3,4\n5,6')
    expect(r.rows.length).toBe(3)
  })

  it('去除列名两端空格', () => {
    const r = parseCsv(' 工号 , 姓名 \nE1,张三')
    expect(r.headers).toEqual(['工号', '姓名'])
  })

  it('处理 Windows 换行', () => {
    const r = parseCsv('a,b\r\n1,2\r\n')
    expect(r.rows).toEqual([['1', '2']])
  })

  it('末行无换行也能解析', () => {
    const r = parseCsv('a,b\n1,2')
    expect(r.rows.length).toBe(1)
  })
})

describe('引号处理', () => {
  it('引号包裹的字段去引号', () => {
    const r = parseCsv('a,b\n"1","2"')
    expect(r.rows[0]).toEqual(['1', '2'])
  })

  it('字段内含逗号', () => {
    const r = parseCsv('a,b\n"张三,李四",2')
    expect(r.rows[0][0]).toBe('张三,李四')
  })

  it('字段内含换行', () => {
    const r = parseCsv('a,b\n"第一行\n第二行",2')
    expect(r.rows[0][0]).toBe('第一行\n第二行')
  })

  it('转义的双引号', () => {
    const r = parseCsv('a\n"他说""你好"""')
    expect(r.rows[0][0]).toBe('他说"你好"')
  })
})

describe('异常输入', () => {
  it('空字符串返回 empty', () => {
    expect(parseCsv('').empty).toBe(true)
  })

  it('空白返回 empty', () => {
    expect(parseCsv('   \n  ').empty).toBe(true)
  })

  it('空文件给出可读错误', () => {
    expect(parseCsv('').error).toBeTruthy()
  })

  it('跳过空行', () => {
    const r = parseCsv('a,b\n1,2\n\n3,4')
    expect(r.rows.length).toBe(2)
  })

  it('列数不足的行被记录为 malformed 而非丢弃', () => {
    // 关键：不能静默丢数据，要让用户在预校验看到
    const r = parseCsv('a,b,c\n1,2')
    expect(r.malformed.length).toBe(1)
    expect(r.rows.length).toBe(1)
  })

  it('列数不足的行被补齐', () => {
    const r = parseCsv('a,b,c\n1,2')
    expect(r.rows[0]).toEqual(['1', '2', ''])
  })

  it('列数多余的行被截断', () => {
    const r = parseCsv('a,b\n1,2,3')
    expect(r.rows[0]).toEqual(['1', '2'])
  })
})

describe('日期归一化', () => {
  it('已是标准格式', () => {
    expect(normalizeDate('2026-10-05')).toBe('2026-10-05')
  })

  it('斜杠格式补零', () => {
    expect(normalizeDate('2026/1/5')).toBe('2026-01-05')
  })

  it('紧凑格式', () => {
    expect(normalizeDate('20261005')).toBe('2026-10-05')
  })

  it('单位数补零', () => {
    expect(normalizeDate('2026-1-5')).toBe('2026-01-05')
  })

  it('无法识别时原样返回（交后端报错更准确）', () => {
    expect(normalizeDate('不是日期')).toBe('不是日期')
  })
})

describe('错误报告导出', () => {
  it('包含表头与数据', () => {
    const csv = toCsv(['行号', '错误码'], [[1, 'X'], [2, 'Y']])
    expect(csv.split('\n')[0]).toBe('行号,错误码')
    expect(csv).toContain('1,X')
  })

  it('含逗号的字段被正确转义', () => {
    const csv = toCsv(['说明'], [['含,逗号']])
    expect(csv).toContain('"含,逗号"')
  })

  it('含引号的字段被转义', () => {
    const csv = toCsv(['说明'], [['他说"你好"']])
    expect(csv).toContain('""你好""')
  })
})

describe('真实场景回归', () => {
  it('Excel 导出的中文考勤表', () => {
    const csv =
      '﻿记录编号,工号,日期,打卡时间\n' +
      'R001,E001,2026/10/5,08:30\n' +
      'R002,E001,2026/10/5,18:05\n'
    const r = parseCsv(csv)
    expect(r.headers).toEqual(['记录编号', '工号', '日期', '打卡时间'])
    expect(r.rows.length).toBe(2)
    expect(normalizeDate(r.rows[0][2])).toBe('2026-10-05')
  })
})
