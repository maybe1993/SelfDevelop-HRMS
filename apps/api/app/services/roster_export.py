"""把花名册已经按权限处理过的栏目写入 Excel。"""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell


def make_workbook(items):
    book = Workbook(write_only=True)
    sheet = book.create_sheet('人事花名册')
    sheet.freeze_panes = 'C2'
    sheet.append(['工号', '姓名', '部门', '状态', '岗位', '手机号', '入职日期', '司龄',
                  '最后工作日期', '最后计薪日期', '合同编号', '合同到期日'])
    for item in items:
        contract = item['contract'] or {}
        values = [item['employee_no'], item['name'], item['department_name'], item['status_label'],
                  item['position_name'], item['phone'], item['hire_date'], (item['tenure'] or {}).get('text'),
                  item['leave_date'], item['last_pay_date'], contract.get('contract_no'), contract.get('end_date')]
        row = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                # 工号中的前导零、像公式的姓名等都按原文字保存。
                cell.data_type = 's'
            row.append(cell)
        sheet.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()
