"""查询每个批次正在采用的工资明细。指定历史明细编号的入口继续直接读取原单。"""

from sqlalchemy import select

from app.models.payroll import PayrollCurrentDetail, PayrollDetail


def current_payroll_detail():
    return select(PayrollCurrentDetail.detail_id).where(
        PayrollCurrentDetail.task_id == PayrollDetail.task_id,
        PayrollCurrentDetail.employee_id == PayrollDetail.employee_id,
        PayrollCurrentDetail.detail_id == PayrollDetail.id,
    ).correlate(PayrollDetail).exists()
