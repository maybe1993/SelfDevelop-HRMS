import { useEffect, useRef, useState } from 'react'
import { Alert, Form, Select } from 'antd'
import { portalApi, type MakeupTimeOptions } from '../api/portal'

export function MakeupTimeChoice({ out = false }: { out?: boolean }) {
  const form = Form.useFormInstance()
  const workDate = Form.useWatch('punch_work_date', form)
  const actualDate = Form.useWatch(out ? 'punch_out_date' : 'punch_date', form)
  const time = Form.useWatch(out ? 'punch_out_time' : 'punch_time', form)
  const name = out ? 'punch_out_time_occurrence' : 'punch_time_occurrence'
  const label = out ? '重复的下班时刻' : '重复的打卡时刻'
  const key = workDate && actualDate && time ? [workDate, actualDate, time].join('|') : ''
  const previous = useRef('')
  const [result, setResult] = useState<{ key: string; data?: MakeupTimeOptions }>()
  useEffect(() => {
    if (previous.current && previous.current !== key) form.setFieldValue(name, undefined)
    previous.current = key
    if (!key) return
    let active = true
    portalApi.makeupTimeOptions(workDate, actualDate, time).then(
      data => {
        if (!active) return
        if (data.status !== 'repeated') form.setFieldValue(name, undefined)
        setResult({ key, data })
      },
      () => { if (active) setResult({ key }) },
    )
    return () => { active = false }
  }, [form, key, name, workDate, actualDate, time])
  const current = result?.key === key ? result : undefined
  const data = current?.data
  const nonexistent = '当地时钟调整时跳过了这个时刻，请修正实际打卡日期或时间。'
  return <>
    {data?.status === 'nonexistent' && <Alert type="warning" showIcon message={nonexistent} />}
    {data?.status === 'repeated' && <Alert type="info" showIcon
      message={data.timezone + ' 的这个钟点出现了两次，请选择实际打卡的那一次。'} />}
    {current && !data && <Alert type="warning" message="暂时无法读取当地时刻，提交时仍须由系统核对。" />}
    <Form.Item name={name} label={label} hidden={data?.status !== 'repeated'} preserve={false}
      rules={[{required: data?.status === 'repeated', message:'请选择第一次或第二次出现的时刻。'},
        {validator: () => data?.status === 'nonexistent' ? Promise.reject(new Error(nonexistent)) : Promise.resolve()}]}>
      <Select aria-label={label} options={data?.options.map(option => ({
        value: option.value, label: (option.value === 'first' ? '第一次' : '第二次') + '（' + option.local_time.slice(-6) + '）',
      }))} />
    </Form.Item>
  </>
}
