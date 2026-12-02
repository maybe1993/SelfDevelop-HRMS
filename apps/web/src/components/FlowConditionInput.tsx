import { useState } from 'react'
import { Input, Select, Space } from 'antd'
import { RoleButton } from './RoleAccess'

const fields = [{ value: 'days', label: '请假天数' }, { value: 'hours', label: '小时数' },
  { value: 'amount', label: '金额' }, { value: 'note', label: '说明文字' }]
const ops = ['>', '>=', '<', '<=', '==', '!='].map((value, i) =>
  ({ value, label: ['大于', '大于等于', '小于', '小于等于', '等于', '不等于'][i] }))
type Row = { field: string; op: string; value: string }
type Group = { join: string; rows: Row[] }
const emptyRow = (): Row => ({ field: 'days', op: '>', value: '' })
const emptyGroups = (): Group[] => [{ join: 'and', rows: [emptyRow()] }]

// 选择模式只接收能完整还原的比较式；原有更复杂的公式用原文编辑。
function parts(text: string) {
  const out: { join: string; text: string }[] = []
  let depth = 0, quote = '', start = 0, join = 'and'
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (quote) {
      if (c === '\\') i++
      else if (c === quote) quote = ''
      continue
    }
    if (c === '"' || c === "'") quote = c
    else if (c === '(') depth++
    else if (c === ')') depth--
    else if (!depth && /\s/.test(c)) {
      const m = /^\s+(and|or)\s+/.exec(text.slice(i))
      if (m) { out.push({ join, text: text.slice(start, i).trim() }); join = m[1]; i += m[0].length - 1; start = i + 1 }
    }
  }
  out.push({ join, text: text.slice(start).trim() })
  return out
}
function readGroups(expr: string): Group[] | null {
  if (!expr.trim()) return emptyGroups()
  const groups: Group[] = []
  for (const chunk of parts(expr)) {
    const text = chunk.text
    const group: Group = { join: chunk.join, rows: [] }
    for (const part of parts(text.startsWith('(') && text.endsWith(')') ? text.slice(1, -1) : text)) {
      if (part.join !== 'and') return null
      const m = /^(days|hours|amount|note)\s*(>=|<=|==|!=|>|<)\s*(.+)$/.exec(part.text)
      if (!m) return null
      let value = m[3].trim()
      if (m[1] === 'note') {
        try { value = JSON.parse(value) } catch { return null }
        if (typeof value !== 'string' || value === '') return null
      } else if (!/^-?\d+(\.\d+)?$/.test(value)) return null
      group.rows.push({ field: m[1], op: m[2], value })
    }
    groups.push(group)
  }
  return groups
}
function expression(groups: Group[]) {
  if (groups.some(g => g.rows.some(r => !r.value.trim() || (r.field !== 'note' && !/^-?\d+(\.\d+)?$/.test(r.value))))) return ''
  return groups.map((g, i) => {
    const body = g.rows.map(r => r.field + ' ' + r.op + ' ' + (r.field === 'note' ? JSON.stringify(r.value) : r.value)).join(' and ')
    return (i ? ' ' + g.join + ' ' : '') + (g.rows.length > 1 ? '(' + body + ')' : body)
  }).join('')
}
export function FlowConditionInput({ value = '', onChange }: { value?: string; onChange?: (value: string) => void }) {
  const [groups, setGroups] = useState(() => readGroups(value) ?? emptyGroups())
  const [raw, setRaw] = useState(() => readGroups(value) === null)
  function update(next: Group[]) { setGroups(next); onChange?.(expression(next)) }
  function changeRow(gi: number, ri: number, patch: Partial<Row>) {
    update(groups.map((g, i) => i !== gi ? g : { ...g, rows: g.rows.map((r, j) => j === ri ? { ...r, ...patch } : r) }))
  }
  return <Space direction="vertical" size={4}>
    {raw ? <Input aria-label="条件公式" value={value} onChange={e => onChange?.(e.target.value)} /> :
      groups.map((g, gi) => <div key={gi}>
        {gi > 0 && <Select aria-label="分组之间的关系" value={g.join} options={[{ value: 'and', label: '同时满足' }, { value: 'or', label: '满足任一组' }]}
          onChange={join => update(groups.map((item, i) => gi === i ? { ...item, join } : item))} />}
        {g.rows.map((r, ri) => <Space wrap key={ri}>
          {ri > 0 && <span>并且</span>}
          <Select aria-label="判断项目" value={r.field} options={fields} onChange={field => changeRow(gi, ri, { field })} />
          <Select aria-label="比较方式" value={r.op} options={ops} onChange={op => changeRow(gi, ri, { op })} />
          <Input aria-label="比较值" placeholder={r.field === 'note' ? '填写文字' : '填写数字'} value={r.value} style={{ width: 105 }}
            onChange={e => changeRow(gi, ri, { value: e.target.value })} />
          {(groups.length > 1 || g.rows.length > 1) && <RoleButton size="small" onClick={() => update(g.rows.length === 1
            ? groups.filter((_, i) => i !== gi)
            : groups.map((item, i) => i === gi ? { ...item, rows: item.rows.filter((_, j) => j !== ri) } : item))}>移除这项</RoleButton>}
        </Space>)}
        <RoleButton size="small" onClick={() => update(groups.map((item, i) => i === gi ? { ...item, rows: [...item.rows, emptyRow()] } : item))}>添加同时满足的条件</RoleButton>
      </div>)}
    <Space wrap>
      {!raw && <RoleButton size="small" onClick={() => update([...groups, { join: 'or', rows: [emptyRow()] }])}>添加另一组条件</RoleButton>}
      <RoleButton size="small" disabled={raw && readGroups(value) === null} onClick={() => {
        if (raw) setGroups(readGroups(value) ?? emptyGroups())
        setRaw(!raw)
      }}>{raw ? '改用选择条件' : '编辑条件公式'}</RoleButton>
    </Space>
  </Space>
}
