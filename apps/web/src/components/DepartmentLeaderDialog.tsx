import { useEffect, useState } from 'react'
import { Alert, Modal, Select } from 'antd'
import { orgApi, type Department } from '../api/client'
import { loadStaffOptions, type StaffOption } from '../utils/staff-options'

export function DepartmentLeaderDialog({ department, onClose, onSaved }: {
  department: Department; onClose: () => void; onSaved: () => void
}) {
  const [people, setPeople] = useState<StaffOption[] | null>(null)
  const [selected, setSelected] = useState<number | undefined>(department.leader_id ?? undefined)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setError('')
    loadStaffOptions('department-leader').then(list => { if (active) setPeople(list) },
      () => { if (active) setError('员工名单未读完整，请重试。') })
    return () => { active = false }
  }, [attempt])
  const save = async () => {
    if (saving || !people || (selected ?? null) === (department.leader_id ?? null)) return
    setSaving(true); setError('')
    try {
      await orgApi.setDepartmentLeader(department.id, selected ?? null, department.leader_id ?? null)
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败，请重新打开部门档案核对。')
    } finally { setSaving(false) }
  }
  const options = (people ?? []).map(p => ({ value: p.id, label: p.name + '（' + p.employee_no + '）' }))
  if (department.leader_id && !options.some(o => o.value === department.leader_id)) {
    options.push({ value: department.leader_id, label: department.leader_name || '原负责人' })
  }
  return <Modal open title={department.name + ' · 部门负责人'} onCancel={onClose} onOk={() => void save()}
    okText="保存负责人" cancelText="取消" confirmLoading={saving}
    okButtonProps={{ disabled: !people || (selected ?? null) === (department.leader_id ?? null) }}>
    {error && <Alert showIcon type="error" message={error} action={!people && <button type="button" onClick={() => setAttempt(attempt + 1)}>重试</button>} />}
    <label>部门负责人
      <Select aria-label="部门负责人" style={{ width: '100%', margin: '8px 0' }} allowClear showSearch optionFilterProp="label"
        placeholder="选择一位在职员工" value={selected} onChange={setSelected} options={options} disabled={!people || saving} />
    </label>
    <p>审批流程选用“部门负责人”时，会将待办交给这里指定的人。没有负责人或负责人无法办理时，由有权限的管理员处理。</p>
  </Modal>
}
