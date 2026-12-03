"""把花名册已经按权限处理过的栏目写入 Excel。"""
from app.services.text_workbook import make_text_workbook


def _rows(items):
    for item in items:
        contract = item['contract'] or {}
        yield [item['employee_no'], item['name'], item['department_name'], item['status_label'],
                  item['position_name'], item['phone'], item['hire_date'], (item['tenure'] or {}).get('text'),
                  item['leave_date'], item['last_pay_date'], contract.get('contract_no'), contract.get('end_date')]


def make_workbook(items):
    headings = ['工号', '姓名', '部门', '状态', '岗位', '手机号', '入职日期', '司龄',
                  '最后工作日期', '最后计薪日期', '合同编号', '合同到期日']
    return make_text_workbook('人事花名册', headings, _rows(items))
