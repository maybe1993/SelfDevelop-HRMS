"""核定旷工由工资方案处理；比较实际金额，不自动叠加扣款。"""
from dataclasses import asdict, replace
from decimal import Decimal
import json
from sqlalchemy import select
from app.services.payroll_calc import run_payroll, PayrollRuleError
from app.services.rule_versions import digest

POLICY='absence-payroll-scheme-v1'
RATIO=('actual_minutes','actual_days','attendance_factor')
EXPLICIT=('absent_minutes','absent_days')


def canonical(value):
    return json.loads(json.dumps(value,default=str,sort_keys=True))


def configuration(items):
    return sorted([canonical(asdict(i)) for i in items],key=lambda i:i['code'])


def prepare(items, fields, restored, attendance, *, allow_deferral=False):
    closed=attendance.get('closing_attendance') or {}
    minutes=closed.get('absent_minutes',0)
    if not minutes:return None
    if (Decimal(fields['absent_minutes'])!=minutes or Decimal(restored['absent_minutes'])!=0
            or Decimal(restored['actual_minutes'])!=Decimal(fields['actual_minutes'])+minutes):
        raise PayrollRuleError('工资采用的旷工分钟与核定考勤不一致，请重新试算')
    actual=run_payroll(items,fields,tax=Decimal(0),
                      allow_intermediate_negative_net=allow_deferral)
    without=run_payroll(items,restored,tax=Decimal(0),
                      allow_intermediate_negative_net=allow_deferral)
    from app.services.payroll_segment_proration import AMOUNT
    names = RATIO + ((AMOUNT,) if AMOUNT in fields and AMOUNT in restored else ())
    ratio=run_payroll(items,fields|{k:restored[k] for k in names},tax=Decimal(0),
                      allow_intermediate_negative_net=allow_deferral)
    explicit=run_payroll(items,fields|{k:restored[k] for k in EXPLICIT},tax=Decimal(0),
                      allow_intermediate_negative_net=allow_deferral)
    effect=without.net_pay-actual.net_pay
    ratio_effect=ratio.net_pay-actual.net_pay
    explicit_effect=explicit.net_pay-actual.net_pay
    if actual.net_pay<0 and not allow_deferral:
        raise PayrollRuleError('旷工及其他扣款已超过本期可发工资，请核对工资方案的扣款上限，再重新试算')
    if effect<0 or ratio_effect<0 or explicit_effect<0:
        raise PayrollRuleError('核定旷工后工资反而增加，请先核对工资方案；本次未完成试算')
    if effect==0 and max(Decimal(fields['base_salary']),Decimal(fields.get('annual_monthly_basis',0)))>0:
        raise PayrollRuleError('本次已核定旷工，但工资方案没有实际扣减工资。请配置出勤折算或旷工扣款公式，再重新试算')
    if ratio_effect>0 and explicit_effect>0:
        raise PayrollRuleError('工资方案同时按出勤折算和旷工扣款减少工资，可能重复扣款。请核对后只采用一套处理方式')
    before={i.code:i for i in without.items}
    # 只有已明确影响本次核定旷工、且设置为计税前扣除的扣款部分调整计税收入。
    taxable={i.code:i.taxable for i in items}
    reduction=sum((max(Decimal(0),i.amount-before[i.code].amount) for i in actual.items
                   if i.item_type=='deduction' and taxable[i.code]),Decimal(0))
    income_reduction=min(actual.gross_pay,reduction)
    reduction=min(actual.taxable_income,reduction)
    result=dict(pre_tax_effect=str(effect),ratio_effect=str(ratio_effect),explicit_effect=str(explicit_effect),
                taxable_reduction=str(reduction),tax_income_reduction=str(income_reduction),gross_pay=str(actual.gross_pay),
                taxable_income=str(max(Decimal(0),actual.taxable_income-reduction)),
                pre_tax_pay=str(actual.net_pay))
    proof=canonical(dict(policy=POLICY,attendance_digest=attendance['digest'],absent_minutes=minutes,
                         items=configuration(items),fields=fields,restored_fields=restored,result=result))
    proof['digest']=digest(proof)
    return proof


def apply_taxable(summary, proof):
    if proof is None:return summary
    return replace(summary,taxable_income=max(Decimal(0),summary.taxable_income-Decimal(proof['result']['taxable_reduction'])))


async def validate(db, task, detail):
    if detail.annual_payroll_basis is not None:
        # 年度工资包含实际扣回和结转，统一由年度复核重新计算整份工资。
        from app.services.annual_payroll import validate
        await validate(db,task,detail)
        return
    snapshot=detail.attendance_snapshot or {}
    minutes=(snapshot.get('closing_attendance') or {}).get('absent_minutes',0)
    if not minutes:
        if detail.absence_payroll_basis is not None:
            raise PayrollRuleError('旷工工资依据与本次考勤不一致，请重新试算')
        return
    from app.models.payroll import SalaryItem
    from app.services.payroll_calc import SalaryItem as CalcItem
    rows=(await db.scalars(select(SalaryItem).where(SalaryItem.scheme_id==task.scheme_id)
                          .execution_options(populate_existing=True))).all()
    items=[CalcItem(code=r.code,name=r.name,formula=r.formula,item_type=r.item_type,calc_order=r.calc_order,
                    taxable=r.taxable,allow_negative=r.allow_negative) for r in rows]
    proof=detail.absence_payroll_basis
    try:
        if not isinstance(proof,dict) or proof['digest']!=digest({k:v for k,v in proof.items() if k!='digest'}):raise ValueError()
        fields={k:Decimal(v) for k,v in proof['fields'].items()}
        restored={k:Decimal(v) for k,v in proof['restored_fields'].items()}
        rebuilt=prepare(items,fields,restored,snapshot)
        if rebuilt!=proof or proof['items']!=configuration(items):raise ValueError()
        result=proof['result']
        if (Decimal(result['pre_tax_pay'])!=detail.net_pay+detail.tax
                or Decimal(result['gross_pay'])!=detail.gross_pay
                or Decimal(result['taxable_income'])!=detail.taxable_income):raise ValueError()
    except (KeyError,TypeError,ValueError,ArithmeticError):
        raise PayrollRuleError('核定旷工的工资公式或金额依据已变化，请重新试算后再锁定') from None
