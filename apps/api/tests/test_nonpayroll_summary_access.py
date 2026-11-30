"""正常登录后的非薪资汇总范围补验；不以纯主体矩阵代替实际角色。"""
from copy import deepcopy
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete,select

from app.models.attendance import AttendanceImportBatch,PunchRecord
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer,login_role,snapshot
from tests.rbac_client import patch_user


async def training_count(s,actor,count,employees):
    response=await actor.get('/api/v1/training/plans');assert response.status_code==200
    plan=next(row for row in response.json() if row['id']==s.plan)
    assert plan['enrolled']==count
    response=await actor.get(f'/api/v1/training/plans/{s.plan}/enrollments');assert response.status_code==200
    assert {row['employee_id'] for row in response.json()}==set(employees)
    assert len(response.json())==count


@pytest.mark.asyncio
async def test_training_summary_real_role_self_unbound_and_function_scope(training_writer):
    s=training_writer;before=await snapshot(s)
    await training_count(s,s.worker,2,[s.people[0],s.people[2]])
    limited=await login_role(s,['training:read'],'self')
    assert (await s.worker.get('/api/v1/training/plans')).status_code==401
    await training_count(s,limited,1,[s.people[0]])
    # 空 employee_id 按兼容约定保持原关联；须明确清除并由正常管理员回读确认。
    assert (await patch_user(s.admin,s.uid,dict(clear_employee=True))).status_code==200
    account=await s.admin.get('/api/v1/rbac/users',params={'user_id':s.uid})
    assert account.status_code==200 and account.json()['total']==1
    row=account.json()['items'][0]
    assert row['id']==s.uid and row['employee_id'] is None
    unbound,response=await s.login();assert response.status_code==200
    assert (await limited.get('/api/v1/training/plans')).status_code==401
    await training_count(s,unbound,0,[])
    denied=await login_role(s,['employee:read'])
    assert (await denied.get('/api/v1/training/plans')).status_code==403
    assert (await denied.get(f'/api/v1/training/plans/{s.plan}/enrollments')).status_code==403
    assert await snapshot(s)==before


async def batch_state(s,ids):
    async with s.factory() as db:
        result={}
        for cls,condition in [(AttendanceImportBatch,AttendanceImportBatch.id.in_(ids)),(PunchRecord,PunchRecord.import_batch_id.in_(ids))]:
            rows=(await db.scalars(select(cls).where(condition).order_by(cls.id))).all()
            result[cls.__tablename__]=[{c.name:deepcopy(getattr(row,c.name)) for c in cls.__table__.columns} for row in rows]
        return result


@pytest.mark.asyncio
async def test_import_summary_real_role_hides_foreign_mixed_and_unattributed_batches(training_writer):
    s=training_writer;prefix='SB-'+uuid4().hex[:16];ids=[];names=[]
    try:
        async with s.factory() as db:
            for index,people in enumerate([[s.people[0]],[s.people[2]],[s.people[0],s.people[2]],[s.people[0]]]):
                batch=AttendanceImportBatch(batch_no=prefix+str(index),source_system='isolated-summary',submitted_by=s.people[0],
                    status='partial' if index==3 else 'success',total_rows=len(people)+(1 if index==3 else 0),
                    success_rows=len(people),failed_rows=1 if index==3 else 0,duplicate_rows=0,
                    errors='[{"message":"合成未关联问题行"}]' if index==3 else None)
                db.add(batch);await db.flush();ids.append(batch.id);names.append(batch.batch_no)
                for number,employee_id in enumerate(people):
                    db.add(PunchRecord(employee_id=employee_id,work_date=date(2026,11,1),punch_type='punch_in',punch_minute=540,
                        source_system='isolated-summary',external_id=f'{prefix}-{index}-{number}',content_hash='a'*64,import_batch_id=batch.id))
            await db.commit()
        before=await batch_state(s,ids)
        company=await login_role(s,['attendance:import'])
        response=await company.get('/api/v1/attendance/import/batches?limit=100');assert response.status_code==200
        rows={row['batch_no']:row for row in response.json()};assert set(names).issubset(rows)
        assert rows[names[2]]['total_rows']==2 and rows[names[3]]['failed_rows']==1
        limited=await login_role(s,['attendance:import'],'self')
        assert (await company.get('/api/v1/attendance/import/batches')).status_code==401
        response=await limited.get('/api/v1/attendance/import/batches?limit=100');assert response.status_code==200
        assert {row['batch_no'] for row in response.json()}=={names[0]}
        own=await limited.get('/api/v1/attendance/import/batches/'+names[0]);assert own.status_code==200
        assert own.json()['total_rows']==own.json()['success_rows']==1 and own.json()['failed_rows']==0
        errors=[]
        for name in names[1:]+[prefix+'missing']:
            response=await limited.get('/api/v1/attendance/import/batches/'+name)
            assert response.status_code==404;errors.append(response.json()['message'])
        assert len(set(errors))==1
        denied=await login_role(s,['attendance:read'])
        for path in ['/api/v1/attendance/import/batches','/api/v1/attendance/import/batches/'+names[0]]:
            assert (await denied.get(path)).status_code==403
        assert await batch_state(s,ids)==before
    finally:
        async with s.factory() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.import_batch_id.in_(ids)))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.id.in_(ids)));await db.commit()
