"""真实工资接口：核定、试算、计税、锁定及旧资料保护，均为服务器合成资料。"""
from copy import deepcopy
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal as D
import pytest
import pytest_asyncio
from sqlalchemy import select
from app.models.attendance import PunchRecord
from app.models.system import Employee
from app.models.hr import SalaryProfile
from app.models.payroll import SalaryItem,PayrollDetail,TaxLedger
from tests.test_attendance_closing_execution import final_lock,locks,basis,expanded,sample,good,BASE


@pytest_asyncio.fixture
async def wage_closed(final_lock):
    s=final_lock
    person=await s.db.get(Employee,s.eid);person.hire_date=datetime(2026,10,1,tzinfo=timezone.utc)
    profile=await s.db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id==s.eid))
    profile.monthly_salary=D('21750')
    item=await s.db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.sid))
    item.formula='base_salary';item.item_type='income';item.taxable=True
    for n in range(31):
        day=date(2026,10,1)+timedelta(days=n)
        if day.day==21:continue
        s.db.add_all([PunchRecord(employee_id=s.eid,work_date=day,punch_type=side,punch_minute=minute,
            source_system='csv',external_id=f'absence-pay-{s.eid}-{day}-{side}',content_hash='d'*64)
            for side,minute in [('punch_in',540),('punch_out',1080)]])
    await s.db.commit();good(await s.recalc())
    s.absence_lock=good(await s.close(),201);s.absence_item_id=item.id
    yield s


async def configure(s,kind):
    item=await s.db.get(SalaryItem,s.absence_item_id,populate_existing=True)
    if kind=='ratio':item.formula='base_salary * attendance_factor'
    elif kind=='income':item.formula='base_salary - hourly_rate * absent_minutes / 60'
    elif kind=='indirect':
        item.item_type='statistical';item.formula='base_salary * attendance_factor'
        s.db.add(SalaryItem(scheme_id=s.sid,code='PAY'+str(s.eid),name='间接计薪',formula=item.code,calc_order=10))
    elif kind in ('deduction','double'):
        item.formula='base_salary * attendance_factor' if kind=='double' else 'base_salary'
        s.db.add(SalaryItem(scheme_id=s.sid,code='ABS'+str(s.eid),name='旷工税前扣款',
            formula='hourly_rate * absent_minutes / 60',item_type='deduction',calc_order=10,taxable=True))
    await s.db.commit()


async def detail(s,task):
    return await s.db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==task)
                            .execution_options(populate_existing=True))


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['ratio','income','indirect','deduction'])
async def test_real_wage_has_one_absence_effect_correct_tax_and_immutable_old_wages(wage_closed,kind):
    s=wage_closed;await configure(s,kind)
    old=(await s.db.scalars(select(PayrollDetail).order_by(PayrollDetail.id))).all()
    original=deepcopy([{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in old])
    task=good(await s.calc())['task_id'];row=await detail(s,task)
    # 沿用原出勤系数先保留4位、薪资项再保留2位的明确口径。
    expected=D('21047.48') if kind in ('ratio','indirect') else D('20750')
    tax=D('481.42') if kind in ('ratio','indirect') else D('472.50')
    assert row.taxable_income==expected and row.tax==tax
    assert row.net_pay==expected-tax
    assert row.absence_payroll_basis['absent_minutes']==480
    assert D(row.absence_payroll_basis['result']['pre_tax_effect'])==D('21750')-expected
    if kind=='deduction':
        adjustment=row.tax_snapshot['absence_wage_adjustment']
        assert D(adjustment['tax_income'])==expected
        assert D(row.tax_snapshot['after']['cumulative_tax_free'])==0
    before={c.name:deepcopy(getattr(row,c.name)) for c in row.__table__.columns if c.name not in ('status','updated_at')}
    good(await s.client.post(f'/api/v1/payroll/tasks/{task}/lock'))
    await s.db.refresh(row)
    assert row.status=='locked'
    assert before=={c.name:getattr(row,c.name) for c in row.__table__.columns if c.name not in ('status','updated_at')}
    ledger=await s.db.scalar(select(TaxLedger).where(TaxLedger.employee_id==s.eid,TaxLedger.tax_year==2026))
    assert ledger.cumulative_income==expected and ledger.cumulative_tax_paid==tax
    ledger_before={c.name:deepcopy(getattr(ledger,c.name)) for c in ledger.__table__.columns}
    good(await s.client.post(f'/api/v1/payroll/tasks/{task}/lock'));await s.db.refresh(ledger)
    assert ledger_before=={c.name:getattr(ledger,c.name) for c in ledger.__table__.columns}
    after=(await s.db.scalars(select(PayrollDetail).where(PayrollDetail.id.in_([r['id'] for r in original]))
        .order_by(PayrollDetail.id).execution_options(populate_existing=True))).all()
    assert original==[{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in after]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,text',[('none','没有实际扣减'),('double','重复扣款')])
async def test_ineffective_or_duplicate_absence_refuses_wage_without_partial_details(wage_closed,kind,text):
    s=wage_closed;await configure(s,kind)
    before=(await s.db.scalars(select(PayrollDetail.id))).all()
    response=await s.calc()
    assert response.status_code==404 and text in response.text
    assert before==(await s.db.scalars(select(PayrollDetail.id))).all()


@pytest.mark.asyncio
async def test_changed_formula_after_trial_and_unlock_refuse_old_wage_lock(wage_closed):
    s=wage_closed;await configure(s,'income');task=good(await s.calc())['task_id'];row=await detail(s,task)
    before=deepcopy(row.absence_payroll_basis)
    item=await s.db.get(SalaryItem,s.absence_item_id);item.formula='base_salary';await s.db.commit()
    response=await s.client.post(f'/api/v1/payroll/tasks/{task}/lock')
    assert response.status_code==409 and '旷工' in response.text
    row=await detail(s,task);assert row.status=='draft' and row.absence_payroll_basis==before
    item=await s.db.get(SalaryItem,s.absence_item_id);item.formula='base_salary - hourly_rate * absent_minutes / 60';await s.db.commit()
    lock=s.absence_lock
    good(await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason='补卡后重新核对')))
    response=await s.client.post(f'/api/v1/payroll/tasks/{task}/lock')
    assert response.status_code==409 and (await detail(s,task)).status=='draft'
