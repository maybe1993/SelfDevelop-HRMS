/** 只格式化系统提示；不改账号、权限码、字段名及原始返回内容。 */
const PERMISSION_GROUPS: Record<string, string> = {
  attendance: '考勤管理', leave: '请假管理', payroll: '薪资管理',
  salary: '薪资档案', insurance: '社保福利', training: '培训管理',
  employee: '员工档案', department: '部门管理', flow: '审批管理',
  portal: '员工中心', system: '系统管理', hr: '人事管理',
}

export function permissionText(code?: string): string {
  if (!code) return '这项功能'
  if (code === 'flow:manage_actions') return '管理审批办理权限'
  if (code === 'payroll:attendance_period_read') return '员工工资考勤周期的查看权限'
  if (code === 'payroll:attendance_period_write') return '员工工资考勤周期的设置权限'
  if (code === 'payroll:document_register') return '工资原件的登记权限'
  if (code === 'payroll:document_read') return '工资原件的查看权限'
  if (code === 'attendance:leave_proof_read') return '请假证明原件的查看权限'
  if (code === 'attendance:overtime_rule_manage') return '加班规则的管理权限'
  const labels: Record<string, string> = {
    'payroll:bank_account_manage': '工资收款资料的维护权限',
    'payroll:bank_export': '银行代发文件的导出权限',
    'attendance:schedule_export': '员工排班的导出权限',
    'employee:roster_export': '花名册的导出权限',
    'employee:contract_attachment_read': '合同原件的查看权限',
    'employee:contract_attachment_upload': '合同原件的上传权限',
    'employee:personnel_attachment_read': '人事档案附件的查看权限',
    'employee:personnel_attachment_upload': '人事档案附件的上传权限',
    'payroll:piecework_read': '计件资料的查看权限',
    'payroll:piecework_write': '计件资料的录入权限',
    'payroll:piecework_review': '计件资料的审核权限',
    'payroll:piecework_price_manage': '计件单价的管理权限',
  }
  if (labels[code]) return labels[code]
  const [group, action] = code.split(':')
  const name = PERMISSION_GROUPS[group]
  if (!name) return '这项功能'
  const actions: Record<string, string> = { read: '查看', write: '维护', create: '新增', update: '修改', delete: '删除', import: '导入', calculate: '计算', lock: '锁定', issue: '发放', export: '导出' }
  return actions[action] ? `${name}的${actions[action]}权限` : `${name}权限`
}

const FIELD_LABELS: Record<string, string> = {
  employee_no: '工号', employee_id: '员工', external_id: '记录编号',
  work_date: '考勤日期', punch_minute: '打卡时间', punch_type: '打卡类型',
  start_date: '开始日期', end_date: '结束日期', start_time: '开始时间', end_time: '结束时间',
  proof_id: '请假证明', start_minute: '开始时间', end_minute: '结束时间',
  username: '用户名', password: '密码', name: '名称', code: '编号',
  department_id: '部门', position_id: '职位', status: '状态',
}

export function fieldText(field: string | null): string {
  if (!field) return '—'
  return FIELD_LABELS[field] ?? (/^[\u4e00-\u9fff（）()、\s]+$/.test(field) ? field : '相关填写项')
}

/** 英文运行错误和校验结构不能直接作为员工操作提示。原文仍保留在 ApiError 中。 */
export function errorText(status: number, message?: string): string {
  if (message && /[\u4e00-\u9fff]/.test(message) && !/Traceback|\bSELECT\b|\bINSERT\b|sqlalchemy|asyncpg/.test(message)) {
    return message.replace(/^Value error,\s*/, '')
  }
  if (status === 0) return '暂时无法连接系统，请检查网络后重试。'
  if (status === 403) return '你没有这项操作的权限，请联系系统管理员核对。'
  if (status === 404) return '记录不存在或当前账号无法查看，请刷新后核对。'
  if (status === 409) return '资料已变化或与现有记录冲突，请刷新后核对，再重新操作。'
  if (status === 422 || status === 400) return '填写内容有误，请检查必填项、日期和数值后重试。'
  return '本次操作未能完成，请稍后重试；如仍有问题，请联系系统管理员。'
}
