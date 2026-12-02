import { Checkbox, Radio, Space, Typography } from 'antd'
import { RoleButton } from './RoleAccess'
import type { FieldMode, StepField, StepFieldAccess } from '../utils/approval-step-fields'

interface Props {
  catalog: StepField[]; copy: boolean; leave: boolean; newStep: boolean
  value?: StepFieldAccess; onChange?: (value: StepFieldAccess) => void
}
export function StepFieldSettings({ catalog, copy, leave, newStep, value, onChange }: Props) {
  if (!catalog.length) return <span>这类申请暂无可设置的表单项目。</span>
  const active = value !== undefined || newStep
  const rules = value ?? {}
  function setMode(key: string, mode: FieldMode) {
    onChange?.({ ...rules, [key]: { mode, required: !copy && mode !== 'hidden' && rules[key]?.required === true } })
  }
  const unknown = Object.keys(rules).filter(k => !catalog.some(f => f.value === k))
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Typography.Text>{leave ? '请假时段由提交人填写。' : ''}申请内容填错时，请驳回给提交人修改。审批人可以另外补充说明。</Typography.Text>
    {!active ? <>
      <span>这个步骤沿用原有的只读显示。需要逐项设置时，可从全部隐藏开始。</span>
      <RoleButton onClick={() => onChange?.({})}>设置本步骤字段</RoleButton>
    </> : <>
      <Typography.Text>未选择的项目默认隐藏。接收人只能看到角色允许查看的内容。</Typography.Text>
      <RoleButton onClick={() => onChange?.(Object.fromEntries(catalog.map(f => [f.value, { mode: 'readonly', required: false }])))}>全部设为只读</RoleButton>
      {unknown.length > 0 && <RoleButton onClick={() => onChange?.(Object.fromEntries(Object.entries(rules).filter(([k]) => !unknown.includes(k))))}>移除已不适用的字段设置（{unknown.length} 项）</RoleButton>}
      {catalog.map(field => {
        const rule = rules[field.value]
        const mode = rule?.mode ?? 'hidden'
        const writable = !copy && field.value === 'note' && field.editable === true
        return <div key={field.value} style={{ borderTop: '1px solid #eee', paddingTop: 8 }}>
          <Typography.Text strong>{field.label}</Typography.Text>
          <div><Radio.Group aria-label={field.label + '的显示方式'} value={copy && mode === 'editable' ? 'readonly' : mode}
            onChange={e => setMode(field.value, e.target.value)}>
            <Radio value="hidden">隐藏</Radio><Radio value="readonly">只读</Radio>
            {writable && <Radio value="editable">可补充说明</Radio>}
          </Radio.Group>
          {!copy && <Checkbox aria-label={field.label + '必填'} disabled={mode === 'hidden'} checked={mode !== 'hidden' && !!rule?.required}
            onChange={e => onChange?.({ ...rules, [field.value]: { mode, required: e.target.checked } })}>必填</Checkbox>}</div>
        </div>
      })}
    </>}
  </Space>
}
