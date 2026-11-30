"""已退还后重新核定并跨年收回的真实工资闭环；原收退款与税费均保留。"""
from decimal import Decimal as D
import pytest
from sqlalchemy import select
from app.models.payroll import TaxLedger
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api,trial,lock,get_detail
from tests.test_annual_recovery_payroll import recoverable,debt,january,original_november
from tests.test_annual_recheck_payroll import reviewed,body,path


@pytest.mark.asyncio
async def test_actual_refund_then_higher_recheck_collects_only_net_gap_next_year(recoverable):
    s=recoverable;await reviewed(s)
    original=await original_november(s)
    december=await trial(s,period='2026-12');assert december.status_code==200,december.json()
    dec=await get_detail(s,december.json()['task_id'])
    assert dec.gross_pay==dec.taxable_income==2000 and dec.tax==0 and dec.net_pay==1020
    assert (await lock(s,december.json()['task_id'])).status_code==200
    after=(await debt(s))['books'][0]['state']
    assert after['balance']['received']=='60.00' and after['balance']['payroll_refunded']=='20.00'
    assert after['balance']['remaining']==after['balance']['refund_due']=='0.00'
    # 已退20后公司实际净收40；再核定55时只应继续收15，不能重收原55或把旧收款改成40。
    check=await body(s,'review-higher-after-refund','55','2027-01')
    result=await s.a.post(path(s),json=check);assert result.status_code==201,result.json()
    after=(await debt(s))['books'][0]['state']
    assert after['registration']['receivable_amount']=='70.00' and after['assessment']['receivable_amount']=='55.00'
    assert after['balance']['remaining']=='15.00' and after['balance']['received']=='60.00' and after['balance']['payroll_refunded']=='20.00'
    await january(s)
    assert not (await debt(s))['books'][0]['source_changed']
    jan=await trial(s,period='2027-01');assert jan.status_code==200,jan.json()
    current=await get_detail(s,jan.json()['task_id']);value=current.annual_payroll_basis['sources']['recovery']
    assert current.gross_pay==current.taxable_income==800 and current.tax==0 and current.net_pay==185
    assert value['annual_recovery_total']=='15.00' and value['annual_refund_total']=='0.00'
    assert value['annual_recoveries'][0]['remaining_after']=='0.00'
    assert (await lock(s,jan.json()['task_id'])).status_code==200
    assert (await lock(s,jan.json()['task_id'])).json()['idempotent']
    after=(await debt(s))['books'][0]['state']
    assert after['status']=='settled' and len(after['events'])==5 and len(after['used_by_wages'])==2
    assert after['balance']==dict(remaining='0.00',received='60.00',payroll_collected='15.00',cancelled='0.00',payroll_refunded='20.00',refund_due='0.00')
    assert await original_november(s)==original
    unchanged=await get_detail(s,december.json()['task_id'])
    assert unchanged.annual_payroll_basis==dec.annual_payroll_basis and unchanged.net_pay==1020
    async with s.factory() as db:
        taxes=list((await db.scalars(select(TaxLedger).where(TaxLedger.employee_id==s.eid).order_by(TaxLedger.tax_year))).all())
        assert [(t.tax_year,t.cumulative_income,t.cumulative_special_deduction)for t in taxes]==[(2026,D(2200),D(1200)),(2027,D(800),D(600))]
    # 原税前工资3000、个人缴费1800、实际净收回55：累计工资净额扣除工资外归还60后为1145。
    assert dec.net_pay+current.net_pay-D(after['balance']['received'])==D(3000)-D(1800)-D(55)
