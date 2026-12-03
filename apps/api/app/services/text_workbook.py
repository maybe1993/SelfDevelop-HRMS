"""生成 Excel，把工号和姓名等文本原样写入。"""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell


def make_text_workbook(title, headings, rows):
    book = Workbook(write_only=True)
    sheet = book.create_sheet(title)
    sheet.freeze_panes = 'C2'
    sheet.append(headings)
    for values in rows:
        row = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = 's'
            row.append(cell)
        sheet.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()
