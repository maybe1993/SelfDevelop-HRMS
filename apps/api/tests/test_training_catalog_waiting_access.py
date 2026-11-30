"""课程与计划修改必须在真实等待后复核维护许可；只在服务器隔离库执行。"""
import asyncio
import json
from copy import deepcopy

import pytest
from sqlalchemy import select,text

from app.models.training import TrainingCourse,TrainingPlan,TrainingEnrollment
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer,wait_for_holder
from tests.rbac_client import patch_role


async def catalog_state(s):
    async with s.factory() as db:
        result={}
        for cls,key in [(TrainingCourse,s.course),(TrainingPlan,s.plan)]:
            row=await db.get(cls,key)
            result[cls.__tablename__]={c.name:deepcopy(getattr(row,c.name)) for c in cls.__table__.columns}
        entries=(await db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.plan_id==s.plan).order_by(TrainingEnrollment.id))).all()
        result['enrollments']=[{c.name:deepcopy(getattr(row,c.name)) for c in TrainingEnrollment.__table__.columns} for row in entries]
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['course','plan'])
@pytest.mark.parametrize('change',['none','permission'])
async def test_training_catalog_update_waiting_permission_change(training_writer,operation,change):
    s=training_writer;before=await catalog_state(s)
    cls,key,field,url=(TrainingCourse,s.course,'name',f'/api/v1/training/courses/{s.course}') if operation=='course' else (
        TrainingPlan,s.plan,'title',f'/api/v1/training/plans/{s.plan}')
    value='正常维护后保存的合成'+('课程' if operation=='course' else '计划')
    holder=s.factory();await holder.begin()
    await holder.execute(select(cls.id).where(cls.id==key).with_for_update())
    pid=await holder.scalar(text('SELECT pg_backend_pid()'))
    pending=asyncio.create_task(s.worker.put(url,json={field:value}))
    try:
        await wait_for_holder(s,pid,pending)
        if change=='permission':
            response=await patch_role(s.admin,s.rid,dict(permission_codes=['training:read']))
            assert response.status_code==200
    finally:
        await holder.rollback();await holder.close()
        response=await asyncio.wait_for(pending,30)
    after=await catalog_state(s)
    print(json.dumps(dict(proof='TRAINING_CATALOG_WAIT_ACCESS',operation=operation,change=change,status=response.status_code,original_records_unchanged=after==before)))
    assert response.status_code==(200 if change=='none' else 401)
    if change=='permission':
        assert after==before
    else:
        expected=deepcopy(before)
        expected[cls.__tablename__][field]=value
        expected[cls.__tablename__]['updated_at']=after[cls.__tablename__]['updated_at']
        assert after==expected
