"""无外键新建的特殊等待：独立事务暂占唯一值后回滚，不伪造请求内部等待。"""
import asyncio
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.insurance import SiPolicy, SiPolicyRate
from app.models.system import Employee
from app.models.training import TrainingCourse, TrainingEnrollment, TrainingPlan
from app.services.insurance import REQUIRED_KINDS
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer, wait_for_holder
from tests.test_training_publish_insurance_waiting_access import insurance_operator
from tests.rbac_client import patch_role


async def original_fixture_state(s):
    async with s.factory() as db:
        state = {}
        for model, condition in [
            (TrainingCourse, TrainingCourse.id == s.course),
            (TrainingPlan, TrainingPlan.id == s.plan),
            (TrainingEnrollment, TrainingEnrollment.plan_id == s.plan),
            (Employee, Employee.id.in_(s.people)),
        ]:
            rows = (await db.scalars(select(model).where(condition).order_by(model.id))).all()
            state[model.__tablename__] = {row.id: {
                column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns
            } for row in rows}
        return state


async def unique_rows(s, operation, code):
    async with s.factory() as db:
        model = TrainingCourse if operation == 'course_create' else SiPolicy
        rows = (await db.scalars(select(model).where(model.code == code).order_by(model.id))).all()
        saved = [{column.name: deepcopy(getattr(row, column.name))
            for column in model.__table__.columns} for row in rows]
        rates = []
        if operation == 'policy_create':
            rate_rows = (await db.scalars(select(SiPolicyRate).where(
                SiPolicyRate.policy_id.in_([row.id for row in rows])).order_by(SiPolicyRate.kind))).all()
            rates = [{column.name: deepcopy(getattr(row, column.name))
                for column in SiPolicyRate.__table__.columns} for row in rate_rows]
        return saved, rates


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['course_create', 'policy_create'])
@pytest.mark.parametrize('change', ['none', 'permission'])
async def test_no_foreign_key_create_rechecks_login_after_unique_wait(training_writer, operation, change):
    s = training_writer
    code = 'UW-' + uuid4().hex[:16]
    policy = operation == 'policy_create'
    actor = await insurance_operator(s) if policy else s.worker
    before = await original_fixture_state(s)
    assert await unique_rows(s, operation, code) == ([], [])
    if policy:
        path = '/api/v1/insurance/policies'
        payload = {'policy': {'code': code, 'name': '正常新增合成政策', 'effective_from': '2026-01-01',
            'remark': '保留新增依据'}, 'rates': [
                {'kind': kind, 'employee_rate': '0.01', 'employer_rate': '0.02',
                    'base_floor': '1000', 'base_ceiling': '30000'} for kind in REQUIRED_KINDS]}
        occupied = SiPolicy(code=code, name='另一事务尚未提交的占用政策', effective_from=date(2026, 1, 1))
    else:
        path = '/api/v1/training/courses'
        payload = {'code': code, 'name': '正常新增合成课程', 'category': 'general',
            'description': '保留新增依据', 'duration_hours': 2, 'lecturer': '合成讲师',
            'content_outline': '合成大纲'}
        occupied = TrainingCourse(code=code, name='另一事务尚未提交的占用课程', status='draft')
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        holder.add(occupied)
        await holder.flush()
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        # 未提交的占用记录对正常读取不可见，但相同唯一值的INSERT必须真正等待。
        assert await unique_rows(s, operation, code) == ([], [])
        pending = asyncio.create_task(actor.post(path, json=payload))
        try:
            await wait_for_holder(s, pid, pending)
            if change == 'permission':
                revoked = await patch_role(s.admin, s.rid, dict(permission_codes=[
                    'insurance:read' if policy else 'training:read']))
                assert revoked.status_code == 200
        finally:
            # 回滚占用事务，正常对照应继续创建，而非把唯一冲突的拒绝误算为权限保护。
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        saved, rates = await unique_rows(s, operation, code)
        originals_preserved = await original_fixture_state(s) == before
        print(json.dumps(dict(proof='NO_FK_CREATE_UNIQUE_WAIT_ACCESS', operation=operation,
            change=change, status=response.status_code, originals_preserved=originals_preserved,
            created_count=len(saved), created_rate_count=len(rates))))
        assert response.status_code == (201 if change == 'none' else 401)
        assert originals_preserved
        if change == 'permission':
            assert saved == [] and rates == []
        else:
            assert len(saved) == 1
            row = saved[0]
            assert row['code'] == code
            assert row['id'] == response.json()['policy_id' if policy else 'course_id']
            if policy:
                assert (row['name'], row['effective_from'], row['status'], row['remark']) == (
                    payload['policy']['name'], date(2026, 1, 1), 'active', '保留新增依据')
                assert len(rates) == 6 and {r['kind'] for r in rates} == set(REQUIRED_KINDS)
                for rate in rates:
                    assert (rate['policy_id'], rate['employee_rate'], rate['employer_rate'],
                        rate['base_floor'], rate['base_ceiling']) == (
                        row['id'], Decimal('.01'), Decimal('.02'), Decimal('1000'), Decimal('30000'))
            else:
                assert (row['name'], row['category'], row['description'], row['duration_hours'],
                    row['lecturer'], row['content_outline'], row['status']) == (
                    payload['name'], 'general', '保留新增依据', Decimal('2'), '合成讲师', '合成大纲', 'draft')
                assert rates == []
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None and not pending.done():
            try:
                await asyncio.wait_for(pending, 30)
            except Exception:
                pass
        async with s.factory() as db:
            if policy:
                await db.execute(delete(SiPolicyRate).where(SiPolicyRate.policy_id.in_(
                    select(SiPolicy.id).where(SiPolicy.code == code))))
                await db.execute(delete(SiPolicy).where(SiPolicy.code == code))
            else:
                await db.execute(delete(TrainingCourse).where(TrainingCourse.code == code))
            await db.commit()
