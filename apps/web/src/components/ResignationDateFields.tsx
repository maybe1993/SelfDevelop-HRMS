import { Alert, Form, Input } from 'antd'

export const resignationDateNote = '考勤算到最后工作日当天。工资按员工原工资方案算到最后计薪日当天。最后计薪日的次日，原账号停用，工资明细由 HR 提供。'
export const directResignationNote = '可以提前登记，也可以补登记已经离职的员工。提前登记时，员工在最后工作日当天仍在岗。'
export function resignationDateText(value: unknown) {
  if (value === '***') return '已隐藏'
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : '未记录，请由HR核对'
}
export function ResignationDateFields() {
  return <>
    <Alert type="info" showIcon message={resignationDateNote} style={{ marginBottom: 12 }} />
    <Form.Item name="last_work_date" label="最后工作日期" preserve={false} rules={[{ required: true, message: '请填写最后工作日期' }]}>
      <Input type="date" />
    </Form.Item>
    <Form.Item name="last_pay_date" label="最后计薪日期" preserve={false} rules={[{ required: true, message: '请填写最后计薪日期' }]}>
      <Input type="date" />
    </Form.Item>
  </>
}
