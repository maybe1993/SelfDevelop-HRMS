"""普通员工从个人假别目录只读自己的额度及公司当前可申请的类型。"""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.models.attendance import LeaveQuota, LeaveType
from tests.test_financial_read_real_role_matrix import (
    accounts, financial_reads, login_mode, payroll_transactions, piece_tax_writer,
)
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_custom_types_and_amounts_follow_account_employee_and_selected_year(financial_reads):
    s = financial_reads
    prefix = 'lv' + uuid4().hex[:10]
    key, inactive, evidence = prefix+'a', prefix+'b', prefix+'c'
    manual = prefix + 'd'
    keys = [key, inactive, evidence, manual]
    try:
        async with s.factory() as db:
            db.add_all([
                LeaveType(key=key, name='合成学习假', balance_unit='hour', balance_step=Decimal('.5'),
                          status='active', quota_mode='annual'),
                LeaveType(key=inactive, name='合成已停用假', status='disabled'),
                LeaveType(key=manual, name='合成手工发放假', status='active', quota_mode='none'),
                LeaveType(key=evidence, name='合成需证明假', status='active', require_proof=True),
            ])
            await db.flush()
            db.add_all([LeaveQuota(employee_id=eid,leave_type=key,year=year,granted_days=grant,
                                   reserved_days=Decimal('.25'),used_days=Decimal('.25'),source='manual')
                        for eid,year,grant in [(s.eid,2027,2),(s.eid,2028,3),(s.pt_people[0],2027,10)]])
            db.add(LeaveQuota(employee_id=s.eid, leave_type=manual, year=2026, granted_days=1,
                              reserved_days=0, used_days=0, source='manual'))
            await db.commit()
        async def read(client, year, manual_state):
            response=await client.get('/api/v1/my/leave-types',params={'on_date':f'{year}-02-01'})
            assert response.status_code==200 and response.json()['on_date']==f'{year}-02-01'
            items={x['key']:x for x in response.json()['items']}
            assert inactive not in items and items[evidence]['require_proof'] is True
            assert items[manual]['balance_state'] == manual_state
            assert items[manual]['remaining_amount'] is None
            assert set(items[key]) == {'key','name','special_kind','balance_unit','balance_step','allow_overdraft',
                                       'overdraft_limit','balance_state','remaining_amount'}
            assert items[key]['balance_state']=='available' and items[key]['balance_unit']=='hour'
            return Decimal(str(items[key]['remaining_amount']))
        clerk = await login_mode(s,'company',['portal:access','leave:read'])
        assert await read(clerk,2027,'not_granted')==12 and await read(clerk,2028,'not_granted')==20
        employee=await login_mode(s,'outside',['portal:access'])
        assert await read(employee,2027,'unlimited')==76
        reader=await role_login(s,['leave:read'],{})
        assert (await reader.get('/api/v1/my/leave-types')).status_code==403
    finally:
        async with s.factory() as db:
            await db.execute(delete(LeaveQuota).where(LeaveQuota.leave_type.in_(keys)))
            await db.execute(delete(LeaveType).where(LeaveType.key.in_(keys)))
            await db.commit()
