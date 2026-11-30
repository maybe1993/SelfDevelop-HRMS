"""本期年度多收款退还与原待扣款的同次核对，不保存或锁定工资。

待退额独立于正常工资，不因正常工资为0丢失。退还增加本期可支付金额，
原缴费、考勤及其他年度待收按原月份顺序扣回；退还不是新增税前收入。
真实工资调用方仍须另核负扣款公式、税费、角色权限和同事务采用记录。
"""
from copy import deepcopy
from decimal import Decimal
from app.services.annual_recovery_core import money
from app.services.annual_recovery_recheck import payroll_returns
from app.services.annual_recovery_allocation import allocate

POLICY='annual-recovery-refund-plan-v1'


def plan(period,employee_id,available_pay,outstanding,current,states):
    regular=money(available_pay,'本期原可支付金额')
    refunds=payroll_returns(period,employee_id,states)
    amount=sum((Decimal(row['amount']) for row in refunds),Decimal(0))
    combined=allocate(period,employee_id,format(regular+amount,'.2f'),outstanding,current,states)
    return dict(policy=POLICY,period=period,employee_id=employee_id,
        original_available=format(regular,'.2f'),annual_refund_total=format(amount,'.2f'),
        annual_refunds=deepcopy(refunds),combined=combined)
