"""服务器隔离反例：权限收回后，排队中的工资调整不得继续保存。"""
import asyncio
import pytest
from sqlalchemy import delete,select,text
from app.models.payroll import PayrollDetail,PayrollAdjustment
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['none','permission','display','scope'])
async def test_adjustment_waiting_rechecks_current_role(payroll_transactions,change):
    s=payroll_transactions
    assert (await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})).status_code==200
    async with s.factory() as db:
        did=await db.scalar(select(PayrollDetail.id).where(PayrollDetail.task_id==s.tids[0]))
        original=await db.get(PayrollDetail,did)
        money=(original.gross_pay,original.net_pay,original.tax,original.tax_snapshot)
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin()
    await blocker.execute(select(PayrollDetail.id).where(PayrollDetail.id==did).with_for_update())
    pending=asyncio.create_task(worker.post(f'/api/v1/payroll/details/{did}/adjustments',json={
        'adjust_type':'supplement','amount':'10.00','reason':'合成等待权限检查'}))
    try:
        for _ in range(400):
            async with s.factory() as db:
                n=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND (query ILIKE '%payroll_adjustment%' OR query ILIKE '%payroll_detail%')"))
            if n:break
            await asyncio.sleep(.025)
        else:raise AssertionError('调整保存未实际进入数据库等待')
        assert not pending.done()
        if change!='none':
            changes={'permission':{'permission_codes':['payroll:read']},
                'display':{'field_visibility':{}},'scope':{'data_scope_type':'self'}}[change]
            if change=='display':
                roles=(await s.a.get('/api/v1/rbac/roles')).json()
                changes['expected_field_visibility']=next(r['field_visibility'] for r in roles if r['id']==s.rid)
            changed=await asyncio.wait_for(patch_role(s.a,s.rid,changes),10)
            assert changed.status_code==200
    finally:
        await blocker.rollback();await blocker.close()
        response=await asyncio.wait_for(pending,10)
    try:
        assert response.status_code==(201 if change=='none' else 401)
        independent, auth = await s.login(is_admin=True)
        assert auth.status_code == 200 and independent.cookies['session_id'] != worker.cookies['session_id']
        reread = await independent.get(f'/api/v1/payroll/details/{did}')
        assert reread.status_code == 200
        assert len(reread.json()['adjustments']) == (1 if change == 'none' else 0)
        assert reread.json()['status'] == ('adjusted' if change == 'none' else 'locked')
        async with s.factory() as db:
            rows=list((await db.scalars(select(PayrollAdjustment).where(PayrollAdjustment.detail_id==did))).all())
            assert len(rows)==(1 if change=='none' else 0)
            detail=await db.get(PayrollDetail,did)
            assert detail.status==('adjusted' if change=='none' else 'locked')
            assert (detail.gross_pay,detail.net_pay,detail.tax,detail.tax_snapshot)==money
    finally:
        async with s.factory() as db:
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id==did));await db.commit()
