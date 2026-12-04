from tests.rbac_client import patch_role, patch_user
"""计件实际API、角色范围、他人审核和工资来源；只在服务器隔离库运行。"""
from datetime import datetime, timezone
from decimal import Decimal as D
from uuid import uuid4
import copy
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from app.models.piecework import PieceworkPrice, PieceworkSheet, PieceworkVersion, PieceworkReview
from app.models.payroll import PayrollDetail, PayrollDetailItem, SalaryItem
from app.models.system import Department, Employee, User, DataScopeRule
from app.services.piecework import checked_lines, PieceworkError, version_payload
from app.services.payroll_calc import SalaryItem as Item, validate_graph, PayrollRuleError
from app.services.rule_versions import digest
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions, read_state

ROOT = '/api/v1/payroll/piecework'
PERMS = ['employee:read', 'portal:access', 'payroll:piecework_read',
         'payroll:piecework_write', 'payroll:piecework_review']


def line(quantity='250.125', price='2.3456', project='合成计件项目', source='合成产量记录'):
    return dict(project=project, quantity=quantity, unit='件', unit_price=price, source=source)


def payload(s, *, eid=None, rows=None):
    return dict(request_id=str(uuid4()), period='2026-11', source_type='manual', reason='合成月份核对',
                entries=[dict(employee_id=eid or s.eid, lines=rows or [line()])])


async def set_piecework_price(s, price, *, project='合成计件项目', period='2026-11', unit='件',
                              employee_id=None, department_id=None, expected_price_id=None, client=None):
    response = await (client or s.a).post(ROOT+'/prices', json=dict(
        project=project, unit=unit, effective_period=period, employee_id=employee_id,
        department_id=department_id, unit_price=price, reason='合成定价说明', expected_price_id=expected_price_id,
    ))
    assert response.status_code == 201, response.text
    return response.json()


async def seed_reviewed_legacy_piecework(s, period, raw_lines):
    """保存升级前的明细形状和审核签名，使历史回读走真实的新版本入口。"""
    assert all('price_id' not in row for row in raw_lines)
    lines, amount = checked_lines(raw_lines)
    async with s.factory.begin() as db:
        sheet = PieceworkSheet(employee_id=s.eid, period=period)
        db.add(sheet)
        await db.flush()
        version = PieceworkVersion(sheet_id=sheet.id, version=1, previous_version_id=None,
            request_key=f'{uuid4()}:{s.eid}', created_by=s.aid, source_type='manual',
            reason='启用单价表前已审核的合成记录', lines=lines, amount=amount)
        version.digest = digest(version_payload(version))
        db.add(version)
        await db.flush()
        db.add(PieceworkReview(version_id=version.id, actor_id=s.uid, action='approved',
            reason='启用单价表前的原审核', version_digest=version.digest))
        return version.id


@pytest_asyncio.fixture
async def piecework_state(payroll_transactions):
    s = payroll_transactions; s.admin = s.a
    prefix = uuid4().hex[:12]
    async with s.factory() as db:
        a = Department(code='PW-A'+prefix, name='计件甲部', level=1, status='active')
        b = Department(code='PW-B'+prefix, name='计件乙部', level=1, status='active')
        db.add_all([a, b]); await db.flush()
        person = await db.get(Employee, s.eid); person.department_id = a.id
        foreign = Employee(employee_no='PW-X'+prefix, name='其他部门合成员工', department_id=b.id,
                           hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc), status='active')
        db.add(foreign); await db.flush()
        db.add(SalaryItem(scheme_id=s.schemes[0], code='PIECE', name='已审核计件收入',
                          formula='piecework_pay', item_type='income', calc_order=2))
        await db.commit(); s.did, s.other_did, s.other_eid = a.id, b.id, foreign.id
    try:
        for department_id in (s.did, s.other_did):
            await set_piecework_price(s, '2.3456', department_id=department_id)
        await set_piecework_price(s, '4', project='合成第二项目', department_id=s.did)
        roles = (await s.admin.get('/api/v1/rbac/roles')).json()
        previous = next(row['field_visibility'] for row in roles if row['id'] == s.rid)
        r = await patch_role(s.admin, s.rid, dict(permission_codes=PERMS,
            field_visibility={'payroll:view_amount': {'piecework': 'visible'}}, expected_field_visibility=previous))
        assert r.status_code == 200, r.text
        r = await patch_user(s.admin, s.uid, dict(employee_id=s.eid))
        assert r.status_code == 200, r.text
        s.worker, r = await s.login(); assert r.status_code == 200
        r = await s.admin.post('/api/v1/attendance/calculate', json=dict(start_date='2026-11-01',
            end_date='2026-11-30', employee_ids=[s.eid]))
        assert r.status_code == 200, r.text
        yield s
    finally:
        async with s.factory() as db:
            sheets = select(PieceworkSheet.id).where(PieceworkSheet.employee_id.in_([s.eid, s.other_eid]))
            versions = select(PieceworkVersion.id).where(PieceworkVersion.sheet_id.in_(sheets))
            await db.execute(delete(PieceworkReview).where(PieceworkReview.version_id.in_(versions)))
            ordered = (await db.scalars(select(PieceworkVersion).where(PieceworkVersion.sheet_id.in_(sheets))
                                       .order_by(PieceworkVersion.id.desc()))).all()
            for version in ordered:
                await db.delete(version)
                await db.flush()
            await db.execute(delete(PieceworkSheet).where(PieceworkSheet.employee_id.in_([s.eid, s.other_eid])))
            await db.execute(delete(PieceworkPrice).where(PieceworkPrice.employee_id.in_([s.eid, s.other_eid])
                | PieceworkPrice.department_id.in_([s.did, s.other_did])))
            user = await db.get(User, s.uid); user.employee_id = None
            person = await db.get(Employee, s.eid); person.department_id = None
            await db.execute(delete(Employee).where(Employee.id == s.other_eid))
            await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id == s.rid))
            await db.flush()
            await db.execute(delete(Department).where(Department.id.in_([s.did, s.other_did])))
            await db.commit()


async def counts(s):
    async with s.factory() as db:
        return [await db.scalar(select(func.count(model.id))) for model in
                (PieceworkSheet, PieceworkVersion, PieceworkReview)]


async def submit(s, body=None, client=None):
    body = body or payload(s)
    for entry in body['entries']:
        if 'expected_version_id' not in entry:
            current = await (client or s.admin).get(ROOT+'/sheets', params=dict(period=body['period'],employee_id=entry['employee_id']))
            assert current.status_code == 200, current.text
            entry['expected_version_id'] = current.json()['items'][0]['id'] if current.json()['items'] else None
    r = await (client or s.admin).post(ROOT+'/batches', json=body)
    assert r.status_code == 201, r.text
    return r.json()['version_ids'][0]


async def approve(s, vid, client=None, action='approved'):
    return await (client or s.worker).post(f'{ROOT}/versions/{vid}/review',
        json=dict(action=action, reason='合成他人审核结果'))


def test_exact_decimal_zero_and_line_totals():
    rows, total = checked_lines([line(), line('3.5', '4', '合成第二项目')])
    assert total == D('600.69') and rows[0]['amount'] == '586.69'
    assert checked_lines([line('0')])[1] == 0


@pytest.mark.parametrize('field,value', [('quantity', True), ('quantity', 1.5), ('quantity', '-1'),
    ('quantity', 'NaN'), ('quantity', '0.00001'), ('unit_price', 'Infinity'), ('unit_price', '-2'),
    ('project', ' '), ('source', ''), ('unit', ' '), ('quantity', '9'*100)])
def test_bad_numeric_or_missing_source_refused(field, value):
    row = line(); row[field] = value
    with pytest.raises(PieceworkError): checked_lines([row])


@pytest.mark.parametrize('items', [
    [Item('P', '计件', 'piecework_pay * attendance_factor')],
    [Item('P', '计件', 'piecework_pay'), Item('P2', '再次计件', 'piecework_pay')],
    [Item('P', '计件', 'piecework_pay'), Item('ALL', '重复收入', 'P + base_salary')],
    [Item('P', '计件', 'piecework_pay', item_type='deduction')],
])
def test_piecework_not_prorated_or_counted_as_income_twice(items):
    with pytest.raises(PayrollRuleError): validate_graph(items)


@pytest.mark.asyncio
async def test_real_two_users_review_replay_and_history(piecework_state):
    s = piecework_state; before = await read_state(s); body = payload(s)
    vid = await submit(s, body); c = await counts(s)
    assert (await approve(s, vid, s.admin)).status_code == 409
    r = await s.admin.post(ROOT+'/batches', json=body)
    assert r.status_code == 201 and r.json()['unchanged'] is True and await counts(s) == c
    changed = copy.deepcopy(body); changed['entries'][0]['lines'][0]['quantity'] = '300'
    assert (await s.admin.post(ROOT+'/batches', json=changed)).status_code == 409
    assert (await approve(s, vid)).status_code == 200
    c = await counts(s); assert (await approve(s, vid)).json()['unchanged'] is True
    assert await counts(s) == c and await read_state(s) == before
    detail = (await s.worker.get(f'{ROOT}/versions/{vid}')).json()
    assert detail['status'] == 'approved' and detail['amount'] == '586.69'
    assert detail['created_by'] == s.aid and detail['review']['actor_id'] == s.uid
    mine = (await s.worker.get(ROOT+'/my', params={'period':'2026-11'})).json()['item']
    assert mine['lines'] == detail['lines'] and 'created_by' not in mine and 'actor_id' not in mine['review']


@pytest.mark.asyncio
async def test_actual_payroll_missing_pending_rejected_and_approved(piecework_state):
    s = piecework_state; before = await read_state(s)
    assert (await s.retrial(0)).status_code == 409 and await read_state(s) == before
    vid = await submit(s)
    assert (await s.retrial(0)).status_code == 409 and await read_state(s) == before
    assert (await approve(s, vid, action='rejected')).status_code == 200
    assert (await s.retrial(0)).status_code == 409 and await read_state(s) == before
    newer = await submit(s, payload(s, rows=[line(), line('3.5','4','合成第二项目')]))
    assert newer != vid and (await approve(s, newer)).status_code == 200
    r = await s.retrial(0); assert r.status_code == 200, r.text
    async with s.factory() as db:
        detail = (await db.scalars(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))).one()
        assert detail.gross_pay == D('100600.69') and detail.tax > 0
        assert detail.piecework_payroll_basis['amount'] == '600.69'
        assert len(detail.piecework_payroll_basis['parameters']['lines']) == 2
    assert (await s.admin.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).status_code == 200
    locked = await read_state(s)
    assert (await s.admin.post(ROOT+'/batches', json=payload(s, rows=[line('1')]))).status_code == 409
    assert await read_state(s) == locked


@pytest.mark.asyncio
async def test_changed_sources_refuse_old_lock_then_retrial(piecework_state):
    s = piecework_state; vid = await submit(s); assert (await approve(s, vid)).status_code == 200
    assert (await s.retrial(0)).status_code == 200; old = await read_state(s)
    await set_piecework_price(s, '3', project='合成替换项目', department_id=s.did)
    newer = await submit(s, payload(s, rows=[line('10', '3', '合成替换项目')]))
    r = await s.admin.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
    assert r.status_code == 409 and r.json()['code'] == 'PAYROLL_PIECEWORK_CHANGED'
    assert await read_state(s) == old
    assert (await approve(s, newer)).status_code == 200
    assert (await s.admin.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).status_code == 409
    assert (await s.retrial(0)).status_code == 200
    assert (await s.admin.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).status_code == 200
    now = await read_state(s); assert D(now['details'][0]['gross']) == D('100030')
    assert (await s.admin.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).json()['idempotent'] is True
    assert await read_state(s) == now


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,visible', [('self',False),('dept',False),('dept_and_children',False),
    ('dept_custom',True),('company',True)])
async def test_normal_login_role_scope_controls_lists_details_and_entire_batch(piecework_state, scope, visible):
    s = piecework_state; own = await submit(s); other = await submit(s, payload(s,eid=s.other_eid))
    body = dict(data_scope_type=scope, department_ids=[s.other_did] if scope=='dept_custom' else [])
    assert (await patch_role(s.admin, s.rid, body)).status_code == 200
    assert (await s.worker.get(ROOT+'/sheets',params={'period':'2026-11'})).status_code == 401
    s.worker, r = await s.login(c=s.worker); assert r.status_code == 200
    rows = (await s.worker.get(ROOT+'/sheets', params={'period':'2026-11'})).json()
    assert rows['total'] == (2 if visible else 1)
    assert (await s.worker.get(f'{ROOT}/versions/{other}')).status_code == (200 if visible else 404)
    choices = (await s.worker.get('/api/v1/staff-options/piecework')).json()
    assert {p['id'] for p in choices['items']} == ({s.eid,s.other_eid} if visible else {s.eid})
    before = await counts(s); batch = payload(s)
    batch['entries'][0]['expected_version_id'] = own
    batch['entries'].append(dict(employee_id=s.other_eid, expected_version_id=other, lines=[line('1')]))
    r = await s.worker.post(ROOT+'/batches', json=batch)
    assert r.status_code == (201 if visible else 404), r.text
    if not visible: assert await counts(s) == before
    assert (await s.worker.get(f'{ROOT}/versions/{own}')).status_code == 200


@pytest.mark.asyncio
async def test_readonly_and_unlinked_employee_cannot_write_or_choose_other_person(piecework_state):
    s = piecework_state; vid = await submit(s); before = await counts(s)
    assert (await patch_role(s.admin, s.rid, dict(permission_codes=['payroll:piecework_read','portal:access']))).status_code == 200
    s.worker, r = await s.login(c=s.worker); assert r.status_code == 200
    assert (await s.worker.get(f'{ROOT}/versions/{vid}')).status_code == 200
    assert (await s.worker.post(ROOT+'/batches',json=payload(s))).status_code == 403
    assert (await approve(s,vid)).status_code == 403 and await counts(s) == before
    assert (await patch_user(s.admin, s.uid, dict(clear_employee=True))).status_code == 200
    s.worker, r = await s.login(c=s.worker); assert r.status_code == 200
    assert (await s.worker.get(ROOT+'/my',params={'period':'2026-11'})).status_code == 403


@pytest.mark.asyncio
async def test_late_failure_rolls_back_whole_import(piecework_state, monkeypatch):
    import app.api.piecework as api
    s = piecework_state; before = await counts(s); old = api.latest_version
    calls = 0
    async def fail_second(db, sheet_id):
        nonlocal calls
        calls += 1
        if calls == 2: raise RuntimeError('isolated failure after first piecework write')
        return await old(db,sheet_id)
    body = payload(s); body['source_type']='import'
    body['entries'].append(dict(employee_id=s.other_eid,lines=[line('2')]))
    with monkeypatch.context() as m:
        m.setattr(api,'latest_version',fail_second)
        with pytest.raises(RuntimeError):await s.admin.post(ROOT+'/batches',json=body)
    assert await counts(s) == before


@pytest.mark.asyncio
async def test_zero_quantity_is_a_reviewed_source_not_missing(piecework_state):
    s = piecework_state; vid = await submit(s,payload(s,rows=[line('0')]))
    assert (await approve(s,vid)).status_code == 200
    assert (await s.retrial(0)).status_code == 200
    async with s.factory() as db:
        detail = (await db.scalars(select(PayrollDetail).where(PayrollDetail.task_id==s.tids[0]))).one()
        assert detail.gross_pay == D('100000') and detail.piecework_payroll_basis['amount']=='0.00'
