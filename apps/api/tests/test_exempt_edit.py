"""豁免编辑保持编号和原范围检查；不参与考勤计算。"""
import pytest
from sqlalchemy import select,func
from app.models.attendance import AttendanceExempt
from tests.test_hs01_scope import sample

PERMS=frozenset({'attendance:read','attendance:write'})

@pytest.mark.asyncio
@pytest.mark.parametrize('change',['reason','employee','department'])
async def test_edit_exempt_keeps_identity_and_hidden_flag(sample,change):
 s=sample;s.set_scope('company',permissions=PERMS)
 row=AttendanceExempt(target_type='employee',target_id=s.people[0].id,reason='before',no_punch_display=False);s.db.add(row);await s.db.commit();rid=row.id
 body=dict(target_type='department' if change=='department' else 'employee',target_id=s.departments[0].id if change=='department' else s.people[1].id if change=='employee' else s.people[0].id,reason='after')
 r=await s.client.put(f'/api/v1/attendance/settings/exempts/{rid}',json=body);assert r.status_code==200,r.text;assert r.json()['id']==rid
 await s.db.refresh(row);assert row.reason=='after' and row.target_id==body['target_id'] and row.target_type==body['target_type'] and row.no_punch_display is False
 assert await s.db.scalar(select(func.count(AttendanceExempt.id)))==1

@pytest.mark.asyncio
@pytest.mark.parametrize('case',['duplicate','foreign_old','foreign_new','missing','read_only'])
async def test_exempt_edit_rejection_preserves_original(sample,case):
 s=sample;s.set_scope('self',permissions=PERMS if case!='read_only' else frozenset({'attendance:read'}))
 own=AttendanceExempt(target_type='employee',target_id=s.people[0].id,reason='own');foreign=AttendanceExempt(target_type='employee',target_id=s.people[3].id,reason='other');s.db.add_all([own,foreign]);await s.db.commit()
 if case=='duplicate':s.set_scope('company',permissions=PERMS)
 rid=foreign.id if case=='foreign_old' else 2147483647 if case=='missing' else own.id
 target=s.people[3].id if case in ['duplicate','foreign_new'] else s.people[0].id
 r=await s.client.put(f'/api/v1/attendance/settings/exempts/{rid}',json=dict(target_type='employee',target_id=target,reason='changed'));assert r.status_code==(403 if case=='read_only' else 404),r.text
 await s.db.refresh(own);await s.db.refresh(foreign);assert own.reason=='own' and foreign.reason=='other' and own.target_id==s.people[0].id and foreign.target_id==s.people[3].id
