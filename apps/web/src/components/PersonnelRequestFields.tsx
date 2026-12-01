import { useEffect, useState } from 'react'
import { Alert, Button, Form, Input, Select } from 'antd'
import { portalApi, type PersonnelOptions } from '../api/portal'

export function PersonnelRequestFields({ transfer }: { transfer: boolean }) {
  const form = Form.useFormInstance()
  const department = Form.useWatch('personnel_department', form) as number | undefined
  const [options, setOptions] = useState<PersonnelOptions>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!transfer) return
    let active = true
    setFailed(false)
    setOptions(undefined)
    portalApi.personnelOptions(department).then(
      result => { if (active) setOptions(result) },
      () => { if (active) setFailed(true) },
    )
    return () => { active = false }
  }, [transfer, department, attempt])

  return <>
    <Form.Item name="personnel_date" label="生效日期" preserve={false}
      extra="提前批准的申请，到生效日才更新员工档案。更改生效日期或调入安排需要重新审批。"
      rules={[{ required: true, message: '请选择生效日期' }]}>
      <Input type="date" />
    </Form.Item>
    {transfer && <>
      {failed && <Alert type="warning" showIcon message="暂时无法读取可选部门和岗位。"
        action={<Button onClick={() => setAttempt(n => n + 1)}>重试</Button>} />}
      <Form.Item name="personnel_department" label="调入部门" preserve={false}
        rules={[{ required: true, message: '请选择调入部门' }]}>
        <Select showSearch optionFilterProp="label" placeholder="选择调入部门" loading={!options && !failed}
          onChange={() => form.setFieldValue('personnel_position', undefined)}
          options={options?.departments.map(row => ({ value: row.id, label: row.name }))} />
      </Form.Item>
      <Form.Item name="personnel_position" label="调入岗位" preserve={false}
        extra="岗位不变可留空。原岗位不适用于调入部门时，请选择新岗位。">
        <Select showSearch allowClear optionFilterProp="label" disabled={!department || !options}
          placeholder={department ? '保留原岗位，或选择新岗位' : '请先选择调入部门'}
          options={options?.positions.map(row => ({ value: row.id, label: row.name }))} />
      </Form.Item>
    </>}
  </>
}
