import { leaveLabel } from '../utils/leave-label'
import { LeaveProofDownload } from './LeaveProofFields'
import { contractActions, contractCategories } from './ContractRequestFields'
import { Alert, Descriptions, Space, Typography } from 'antd'
import { makeupTargetText, type TodoItem } from '../api/portal'

const labels: Record<string,string> = {
  note:'填写说明',reason:'原因',new_salary:'调整后工资（元）',old_salary:'调整前工资（元）',
  salary:'工资金额（元）',amount:'金额（元）',monthly_salary:'月薪（元）',annual_salary:'年薪（元）',
  base_salary:'基本工资（元）',old_amount:'原金额（元）',new_amount:'新金额（元）',
  salary_before:'调整前工资（元）',salary_after:'调整后工资（元）',
  declared_base:'申报基数（元）',si_base:'社保基数（元）',hf_base:'公积金基数（元）',
  old_base:'原基数（元）',new_base:'新基数（元）',insurance_base:'参保基数（元）',
  phone:'手机号',mobile:'手机号',mobile_phone:'手机号',telephone:'联系电话',email:'邮箱',address:'住址',
  emergency_contact:'紧急联系人',emergency_phone:'紧急联系电话',contact_phone:'联系电话',applicant_phone:'申请人电话',
  id_card:'身份证号',id_card_masked:'证件号',id_number:'证件号',identity_number:'证件号',
  identity_card:'身份证号',identity_card_number:'身份证号',certificate_no:'证件号',
  bank_account:'银行账号',bank_card:'银行卡号',bank_card_no:'银行卡号',bank_account_no:'银行账号',account_number:'银行账号',
  birth_date:'出生日期',hire_date:'入职日期',leave_date:'离职日期',tenure:'工龄',employed_months:'任职月数',
  effective_date:'生效日期',target_department_name:'调入部门',target_position_name:'调入岗位',department_id:'所选部门',position_id:'所选职位',manager_id:'所选直属上级',
  last_work_date:'最后工作日期',last_pay_date:'最后计薪日期',
  salary_kind:'工资类型',contract_action:'办理事项',contract_category:'合同性质',source_contract_no:'原合同编号',remark:'合同备注',
  contract_no:'合同编号',contract_type:'合同类型',start_date:'开始日期',end_date:'结束日期',
  signed_date:'签订日期',probation_months:'试用期月数',course_id:'所选课程',training_plan_id:'所选培训计划',plan_id:'所选计划',
  training_plan_name:'所选培训计划',
  date:'日期',ot_date:'加班日期',days:'请假天数',hours:'小时数',start_time:'开始时刻',end_time:'结束时刻',time:'实际打卡时刻',
  work_date:'排班日期',out_date:'实际下班日期',out_time:'下班时刻',punch_type:'打卡类型',
  employee_name:'员工姓名',old_shift_name:'原班次',new_shift_name:'申请班次',
  leave_type:'假别',ot_kind:'加班类型',time_mode:'申报时间方式',destination:'目的地',correct_existing:'更正已有打卡',
  detail:'申请明细',details:'申请明细',data:'填写内容',form:'填写内容',parameters:'填写项目',payload:'填写内容',
  unit_price:'单价（元）',price:'价格（元）',piecework_pay:'计件金额（元）',gross_pay:'应发工资（元）',net_pay:'实发工资（元）',tax:'个税（元）',
}
const hiddenKeys = new Set(['proof', 'proof_id', 'require_proof', 'title','applicant_employee_id','applicant_id','applicant_name','employee_id','employee_no',
  'contract_id','expected_contract_version','expected_salary_version','user_id','request_type','business_type','business_id','status','action_count','template_version_id'])
const choices: Record<string,Record<string,string>> = {
  ot_kind:{workday:'工作日',restday:'休息日',holiday:'法定节假日'},punch_type:{punch_in:'上班卡',punch_out:'下班卡'},
  salary_kind:{monthly:'月薪',annual:'年薪'},contract_action:contractActions,contract_category:contractCategories,
  time_mode:{specified:'已填写起止时刻'},contract_type:{fixed_term:'固定期限',open_ended:'无固定期限'},
}
const references: Record<string,string> = {department_id:'部门',position_id:'职位',manager_id:'直属上级',
  course_id:'课程',training_plan_id:'培训计划',plan_id:'计划'}
function fields(value: Record<string,unknown>) {
  return Object.entries(value).filter(([key]) => {
    if (key.startsWith('_') || hiddenKeys.has(key)) return false
    if (key === 'department_id' && value.target_department_name) return false
    if (key === 'position_id' && value.target_position_name) return false
    if (key === 'training_plan_id' && typeof value.training_plan_name === 'string' && value.training_plan_name.trim()) return false
    return true
  })
}
const own = (value:object,key:string) => Object.prototype.hasOwnProperty.call(value,key)
export const approvalFieldLabel = (key:string,index:number) => own(labels,key) ? labels[key] : `其他填写内容${index+1}`
function choice(field:string,value:string,leaveName?:string) {
  if (field === 'leave_type') return leaveLabel(value,leaveName)
  const options = own(choices,field) ? choices[field] : undefined
  return options && own(options,value) ? options[value] : value
}
export function ApprovalFieldValue({value,field,leaveName}: {value:unknown;field:string;leaveName?:string}) {
  if (value === null || value === undefined || value === '') return <>未填写</>
  if (own(references,field) && value !== '***' && (typeof value === 'string' || typeof value === 'number')) return <>原单只记录了编号，请先由HR核对{references[field]}名称。</>
  if (typeof value === 'boolean') return <>{value?'是':'否'}</>
  if (typeof value === 'string' || typeof value === 'number') return <>{choice(field,String(value),leaveName)}</>
  if (Array.isArray(value)) return <Space direction="vertical">{value.map((row,index) => <span key={index}>第{index+1}项：<ApprovalFieldValue value={row} field={field}/></span>)}</Space>
  if (typeof value === 'object') return <Space direction="vertical">{fields(value as Record<string,unknown>).map(([key,row],index) =>
    <span key={key}>{approvalFieldLabel(key,index)}：<ApprovalFieldValue value={row} field={key}/></span>)}</Space>
  return <>内容需核对</>
}

type VisibleApproval = Pick<TodoItem, 'business_type' | 'form' | 'leave_type_label' | 'proof' | 'step_notes' | 'can_act' | 'review_message' | 'content_hidden'>
export function ApprovalContent<T extends VisibleApproval>({item}: {item:T}) {
  return <Space direction="vertical" size={4} style={{width:'100%'}}>
    {item.review_message ? <Alert type={item.can_act?'info':'warning'} showIcon message={item.review_message}/> :
      item.content_hidden && <Typography.Text type="secondary">部分个人资料已按角色设置隐藏或部分显示。</Typography.Text>}
    {item.business_type === 'makeup' && item.can_act === true && <Typography.Text type="secondary">{makeupTargetText(item.form)}</Typography.Text>}
    {item.business_type === 'leave' && item.proof && <LeaveProofDownload key={item.proof.id} proof={item.proof} />}
    {item.step_notes?.map((entry, index) => <Typography.Paragraph key={index}>
      {entry.node_name}补充说明：{entry.note}
    </Typography.Paragraph>)}
    <Descriptions size="small" column={1} items={fields(item.form ?? {}).map(([key,value],index) => ({
      key,label:approvalFieldLabel(key,index),children:<ApprovalFieldValue value={value} field={key} leaveName={item.leave_type_label}/>,
    }))}/>
  </Space>
}
