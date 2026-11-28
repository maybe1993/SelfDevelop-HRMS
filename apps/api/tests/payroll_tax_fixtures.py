"""测试明确核对个税政策和期初，不让新规则通过隐式默认继续零计税。"""
from datetime import date
from app.models.payroll_tax_config import PayrollTaxPolicy,PayrollTaxInput
from app.services.payroll_tax import TAX_BRACKETS,SPECIAL_DEDUCTION_MONTHLY
from app.services.payroll_tax_settlement import BALANCES


async def seed_tax_configuration(db,employee_ids,periods=('2026-11',),actor=0):
    policy=PayrollTaxPolicy(name='合成累计预扣政策',effective_from=date(2020,1,1),source='隔离测试明确配置，不用于正式资料',created_by=actor,
        parameters=dict(monthly_threshold='5000',brackets=[dict(lower=str(x.lower),upper=str(x.upper) if x.upper is not None else None,rate=str(x.rate),quick_deduction=str(x.quick_deduction)) for x in TAX_BRACKETS]))
    db.add(policy);await db.flush()
    for eid in employee_ids:
        for period in periods:
            db.add(PayrollTaxInput(employee_id=eid,period=period,version=1,policy_id=policy.id,created_by=actor,
                reason='隔离测试明确核对期初为0',parameters=dict(tax_method='resident_cumulative',special_additional={k:'0' for k in SPECIAL_DEDUCTION_MONTHLY},other_deduction='0',
                    opening={**{k:'0' for k in BALANCES},'months_paid':0})))
    await db.flush()
    return policy.id
