import { Alert, Form, Input } from 'antd'

export const resignationDateNote = '最后工作日期的次日起停止考勤，最后计薪日期的次日起原账号不能登录；此后的工资明细由HR提供。请按实际情况分别填写两个日期。'
export const directResignationNote = '可以先登记今天或未来的离职安排，最后工作日当天仍为在职。请以保存后的办理说明和实际员工状态为准。'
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
