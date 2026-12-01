"""原R19专属诊断；须显式选择本文件，不参加常规自动收集。"""
import asyncio
from copy import deepcopy
import json

import pytest
from sqlalchemy import select, text

from app.models.annual_payment import AnnualBalanceEvent, AnnualPaymentPlan, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import (PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask,
                                PayslipIssue, SalaryItem, SalaryScheme, TaxLedger)
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import DataScopeRule, Employee, Permission, Role, RolePermission, User, UserRole
from app.services.attendance_freshness import lock_employees
from tests.rbac_client import patch_user
from tests.test_annual_payroll_api import annual_api  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


BUSINESS_MODELS = (Employee, AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule, SalaryProfile,
    EmployeeInsurance, SiPolicy, SiPolicyRate, SalaryScheme, SalaryItem, PayrollTask, PayrollDetail,
    PayrollDetailItem, PayrollAdjustment, PayslipIssue, TaxLedger, PayrollTaxInput, PayrollTaxPolicy,
    AnnualPaymentPlan, AnnualPayrollRecord, AnnualBalanceEvent, AnnualRecoveryRegistration, AnnualRecoveryEvent)
AUTH_MODELS = (User, Role, Permission, RolePermission, UserRole, DataScopeRule)


def require(value, message):
    # 不让pytest展开全字段资料、SQL或绑定值。
    if not value:
        raise AssertionError(message)


async def snapshot(s, models):
    async with s.factory() as db:
        return {model.__tablename__: {row['id']: deepcopy(dict(row))
                for row in (await db.execute(select(model.__table__))).mappings()}
                for model in models}


async def observe_employee_reference(s, holder_pid, pending):
    for _ in range(400):
        async with s.factory() as db:
            rows = (await db.execute(text(r'''
                SELECT a.pid, a.backend_start,
                  a.query ~* '^\s*SELECT\s' AND
                    a.query ~* 'FROM\s+"?employee"?(\s|$)' AND
                    a.query ~* 'FOR\s+KEY\s+SHARE' AS employee_key_share_sql,
                  position('update app_user' in lower(a.query))>0 AS legacy_update_observer_match,
                  EXISTS (SELECT 1 FROM pg_locks w JOIN pg_locks h
                    ON h.locktype=w.locktype AND h.transactionid=w.transactionid
                    WHERE w.pid=a.pid AND h.pid=:holder AND NOT w.granted AND h.granted
                      AND w.locktype='transactionid' AND w.mode='ShareLock' AND h.mode='ExclusiveLock')
                    AS same_holder_transaction_edge,
                  EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=a.pid AND l.granted
                    AND l.relation=to_regclass('employee') AND l.mode='RowShareLock') AS employee_relation_lock,
                  EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=a.pid AND l.granted
                    AND l.relation=to_regclass('app_user') AND l.mode='RowShareLock') AS account_relation_lock
                FROM pg_stat_activity a
                WHERE a.datname=current_database() AND a.state='active' AND a.wait_event_type='Lock'
                  AND a.pid<>:holder AND :holder=ANY(pg_blocking_pids(a.pid))
            '''), {'holder': holder_pid})).mappings().all()
        matched = [dict(row) for row in rows if row['employee_key_share_sql']
                   and row['same_holder_transaction_edge'] and row['employee_relation_lock']
                   and row['account_relation_lock']]
        require(len(matched) <= 1, '同一员工锁出现多个匹配请求，不能唯一确认本次账号关联')
        if matched:
            require(not pending.done(), '账号请求已结束，不能把历史观察当作当前等待')
            return matched[0]
        require(not pending.done(), '账号请求已结束，没有观察到指定员工锁到账号关联的实际等待')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到同一holder到Employee FOR KEY SHARE的完整锁边；诊断不通过')


async def transaction_released(s, observed):
    async with s.factory() as db:
        return bool(await db.scalar(text('''
            SELECT NOT EXISTS (SELECT 1 FROM pg_stat_activity a
                WHERE a.pid=:pid AND a.backend_start=:started
                  AND (a.xact_start IS NOT NULL OR a.backend_xid IS NOT NULL))
              AND NOT EXISTS (SELECT 1 FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                WHERE a.pid=:pid AND a.backend_start=:started
                  AND l.locktype IN ('transactionid','advisory'))
        '''), {'pid': observed['pid'], 'started': observed['backend_start']}))


async def finish_request(s, pending, observed):
    """先由调用处释放自己的员工锁；不用外层Task取消假装事务已回滚。"""
    try:
        return await asyncio.wait_for(asyncio.shield(pending), 30)
    except asyncio.TimeoutError:
        if observed is not None:
            try:
                async with s.factory() as db:
                    await db.execute(text('''
                        SELECT pg_cancel_backend(pid) FROM pg_stat_activity
                        WHERE pid=:pid AND backend_start=:started AND datname=current_database()
                          AND pid<>pg_backend_pid() AND state='active'
                    '''), {'pid': observed['pid'], 'started': observed['backend_start']})
            except Exception:
                raise AssertionError('本次已定位连接未完成精确取消，不能确认清理') from None
            try:
                await asyncio.wait_for(asyncio.shield(pending), 15)
            except Exception:
                pass
            released = await transaction_released(s, observed)
            print(json.dumps(dict(proof='EMPLOYEE_REFERENCE_DIAGNOSTIC_CLEANUP',
                request_pid=observed['pid'], request_ended=pending.done(), transaction_ended=released,
                outer_task_cancelled=pending.cancelled(), diagnostic_passed=False)))
        raise AssertionError('释放员工锁后账号请求仍未正常收齐；不能记录诊断或自动清理通过') from None
    except Exception:
        raise AssertionError('账号关联请求异常退出，未达到原200条件；不输出SQL或绑定值') from None


@pytest.mark.asyncio
@pytest.mark.parametrize('no_key', [False, True])
async def test_employee_reference_wait_diagnostic_only(annual_api, no_key):
    s = annual_api
    before_business = await snapshot(s, BUSINESS_MODELS)
    before_auth = await snapshot(s, AUTH_MODELS)
    require(before_auth['app_user'][s.aid]['employee_id'] is None, '原独立账号应尚未关联本次员工')
    holder = s.factory()
    pending = response = observed = None
    completed_before_release = False
    await holder.begin()
    try:
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        locked = await lock_employees(holder, [s.eid], no_key=no_key)
        require([row.id for row in locked] == [s.eid], '未锁到本次指定员工')
        pending = asyncio.create_task(patch_user(s.a, s.aid, dict(employee_id=s.eid)))
        if no_key:
            response = await asyncio.wait_for(asyncio.shield(pending), 10)
            assert response.status_code == 200 and holder.in_transaction()
            async with s.factory() as db:
                linked = await db.scalar(select(User.employee_id).where(User.id == s.aid))
            require(linked == s.eid and holder.in_transaction(), '员工锁未释放时，正常关联没有实际保存')
            completed_before_release = True
        else:
            observed = await observe_employee_reference(s, holder_pid, pending)
            require(holder.in_transaction() and not pending.done(), '原员工锁与账号等待未同时存在')
            require(await snapshot(s, BUSINESS_MODELS) == before_business, '等待期间原工资税费或业务资料改变')
            require(await snapshot(s, AUTH_MODELS) == before_auth, '等待尚未释放，账号关联已发生变化')
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            response = await finish_request(s, pending, observed)
    assert response.status_code == 200
    after_business, after_auth = await snapshot(s, BUSINESS_MODELS), await snapshot(s, AUTH_MODELS)
    require(after_business == before_business, '账号关联改变了原工资、税费、年度记录或业务资料')
    original = before_auth['app_user'][s.aid]
    saved = after_auth['app_user'][s.aid]
    require(saved['employee_id'] == s.eid, '请求200后没有正确关联指定员工')
    require(saved['session_version'] == original['session_version'] + 1, '正常关联后的登录版本变化不符')
    unchanged_fields = set(original) - {'employee_id', 'session_version', 'updated_at'}
    require(all(original[key] == saved[key] for key in unchanged_fields), '账号关联改动了其他原账号字段')
    expected_auth = deepcopy(before_auth)
    expected_auth['app_user'][s.aid] = saved
    require(after_auth == expected_auth, '本次关联改动了其他账号、角色、权限或范围')
    observed_proof = {}
    if observed is not None:
        ended = await transaction_released(s, observed)
        require(ended, '账号响应结束后原数据库事务或锁仍未释放')
        observed_proof = dict(request_pid=observed['pid'], transaction_ended=ended,
            same_holder_transaction_edge=observed['same_holder_transaction_edge'],
            legacy_update_observer_match=observed['legacy_update_observer_match'])
    print(json.dumps(dict(proof='EMPLOYEE_REFERENCE_WAIT_DIAGNOSTIC', employee_table='employee',
        account_table='app_user', holder_pid=holder_pid, no_key=no_key,
        completed_before_holder_release=completed_before_release,
        employee_key_share_wait_observed=observed is not None,
        account_association_correct=True, original_wages_taxes_business_unchanged=True,
        only_expected_account_fields_changed=True, diagnostic_passed=True, **observed_proof)))
