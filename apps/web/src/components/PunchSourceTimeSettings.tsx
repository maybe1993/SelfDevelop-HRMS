import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, Modal, Select, Space } from 'antd'
import { api } from '../api/client'

const path = '/v1/attendance/import/source-time-settings'
const labels = {
  employee_local: '员工排班所在地的当地时间',
  beijing: '北京时间',
  explicit_offset: '每条记录自带时差',
}
type Mode = keyof typeof labels
type Source = {source_system: string; current_version_id: number | null; time_mode: Mode | null}
type Sources = {items: Source[]; can_manage: boolean}

function SourceForm() {
  const [sources, setSources] = useState<Sources>()
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState<string>()
  const [newName, setNewName] = useState('')
  const [mode, setMode] = useState<Mode>()
  const [newSource, setNewSource] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const source = newSource ? newName.trim() : selected
  const current = sources?.items.find(item => item.source_system === source)
  useEffect(() => {
    let active = true
    setSources(undefined)
    setError('')
    api.get<Sources>(path).then(data => {
      if (!Array.isArray(data.items) || typeof data.can_manage !== 'boolean') throw new Error('来源列表读取不完整，请重试。')
      if (active) setSources(data)
    }).catch(err => { if (active) setError(err instanceof Error ? err.message : '无法读取来源设置。') })
    return () => { active = false }
  }, [attempt])
  async function save() {
    if (!sources?.can_manage || !source || !mode || saving || (newSource && current)) return
    setSaving(true); setError(''); setMessage('')
    try {
      const result = await api.post<{source_system:string; time_mode:Mode}>(path + '/' + encodeURIComponent(source) + '/versions',
        {time_mode:mode, expected_version_id:current?.current_version_id ?? null})
      if (result.source_system !== source || result.time_mode !== mode) throw new Error('保存结果需要核对，请重新读取来源设置。')
      setSelected(source); setNewSource(false); setMode(undefined)
      setMessage('已登记 ' + source + ' 的设备时间为“' + labels[mode] + '”。')
      setAttempt(n => n + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法保存，请核对来源后再试。')
    } finally { setSaving(false) }
  }
  return <>
    {error && <Alert showIcon type="error" message={error} action={<Button onClick={() => {setMode(undefined); setAttempt(n => n + 1)}}>重新读取</Button>} />}
    {message && <Alert showIcon type="success" message={message} />}
    {sources && <Form layout="vertical" disabled={saving}>
      <Form.Item label="打卡来源">
        <Select aria-label="打卡来源" showSearch optionFilterProp="label" value={newSource ? undefined : selected}
          placeholder="选择设备或导入来源" options={sources.items.map(item => ({value:item.source_system,
            label:item.source_system === 'browser_csv' ? '网页上传的打卡文件（browser_csv）' : item.source_system}))}
          onChange={value => {setSelected(value); setNewSource(false); setMode(undefined); setError(''); setMessage('')}} />
      </Form.Item>
      {sources.can_manage && <Button onClick={() => {setNewSource(true); setNewName(''); setMode(undefined); setMessage(''); setError('')}}>登记新来源</Button>}
      {newSource && sources.can_manage && <Form.Item label="新来源名称"><Input aria-label="新来源名称" maxLength={32}
        value={newName} onChange={e => setNewName(e.target.value)} /></Form.Item>}
      {source && <p>{current?.time_mode ? '当前采用：' + labels[current.time_mode] : '此来源尚未设置时间形式。'}</p>}
      {sources.can_manage && source && <Space direction="vertical">
        <Select aria-label="设备提供的时间" placeholder="选择设备提供的时间" value={mode}
          options={Object.entries(labels).map(([value,label]) => ({value,label}))} onChange={setMode} style={{minWidth:260}} />
        {newSource && current && <Alert type="warning" message="这个来源已经登记，请从上方列表选择。" />}
        <Button type="primary" disabled={!mode || mode === current?.time_mode || (newSource && !!current)} onClick={() => void save()}>保存来源时间设置</Button>
      </Space>}
    </Form>}
  </>
}

export function PunchSourceTimeSettings() {
  const [open, setOpen] = useState(false)
  return <>
    <Button onClick={() => setOpen(true)} style={{marginBottom:12}}>打卡来源时间设置</Button>
    <Modal open={open} title="打卡来源时间设置" footer={null} onCancel={() => setOpen(false)}>
      {open && <SourceForm />}
    </Modal>
  </>
}
