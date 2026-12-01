"""历史工资原件API的真实角色、原字节、字段权限与事务等待；仅服务器隔离库。"""
import asyncio
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import re
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from openpyxl import Workbook
from openpyxl.comments import Comment
from sqlalchemy import delete, event, select, text, update

from app.models.hr import LifecycleEvent, SalaryProfile, TransferRecord
from app.models.insurance import EmployeeInsurance
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.payroll_source_document import PayrollSourceBlob, PayrollSourceDocument
from app.models.system import DataScopeRule, Employee, Role, RolePermission, User, UserRole
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer

BASE = '/api/v1/payroll/source-documents'
PERMISSIONS = ['payroll:document_register', 'payroll:document_read']
FULL = {'payroll:view_amount': {'payroll': 'visible'}}


async def role_client(s, *, permissions=None, policy=None, scope='company'):
    result = await s.admin.get('/api/v1/rbac/roles')
    assert result.status_code == 200
    current = next(row for row in result.json() if row['id'] == s.rid)
    updated = await patch_role(s.admin, s.rid, dict(permission_codes=permissions if permissions is not None else PERMISSIONS,
        data_scope_type=scope, field_visibility=FULL if policy is None else policy,
        expected_field_visibility=current['field_visibility']))
    assert updated.status_code == 200, updated.text
    client, response = await s.login()
    assert response.status_code == 200
    return client


async def state(s):
    detail_ids = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(s.tids))
    conditions = [
        (PayrollSourceBlob, True),
        (PayrollSourceDocument, PayrollSourceDocument.created_by.in_([s.uid, s.aid])),
        (Employee, Employee.id.in_([*s.people, s.eid])),
        (LifecycleEvent, LifecycleEvent.employee_id.in_(s.people)),
        (TransferRecord, TransferRecord.employee_id.in_(s.people)),
        (SalaryProfile, SalaryProfile.employee_id == s.eid),
        (EmployeeInsurance, EmployeeInsurance.employee_id == s.eid),
        (PayrollTask, PayrollTask.id.in_(s.tids)),
        (PayrollDetail, PayrollDetail.task_id.in_(s.tids)),
        (PayrollDetailItem, PayrollDetailItem.detail_id.in_(detail_ids)),
        (TaxLedger, TaxLedger.employee_id == s.eid),
    ]
    result = {}
    async with s.factory() as db:
        for model, condition in conditions:
            rows = (await db.execute(select(*model.__table__.columns).where(condition))).mappings().all()
            keys = [column.name for column in model.__table__.primary_key.columns]
            result[model.__tablename__] = {tuple(row[key] for key in keys): deepcopy(dict(row)) for row in rows}
    return result


@pytest_asyncio.fixture
async def document_api(training_writer, payroll_transactions):
    s = training_writer
    assert s is payroll_transactions
    s.doc_hashes = set()
    async with s.factory() as db:
        s.doc_people = {row.id: (row.employee_no, row.name) for row in
            (await db.scalars(select(Employee).where(Employee.id.in_(s.people)))).all()}
    locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
    assert locked.status_code == 200, locked.text
    try:
        s.doc_worker = await role_client(s)
        yield s
    finally:
        async with s.factory() as db:
            ids = select(PayrollSourceDocument.blob_digest).where(PayrollSourceDocument.created_by.in_([s.uid, s.aid]))
            hashes = set((await db.scalars(ids)).all()) | s.doc_hashes
            await db.execute(delete(PayrollSourceDocument).where(PayrollSourceDocument.created_by.in_([s.uid, s.aid])))
            await db.execute(delete(PayrollSourceBlob).where(PayrollSourceBlob.digest.in_(hashes),
                ~PayrollSourceBlob.digest.in_(select(PayrollSourceDocument.blob_digest))))
            # 本例正常调动产生的流水只能清理本例员工，不能影响旧数据。
            await db.execute(delete(TransferRecord).where(TransferRecord.employee_id.in_(s.people)))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(s.people)))
            await db.commit()


def csv_file(s, *, employees=None, extra=None, unknown=False):
    people = employees or [s.people[1]]
    header = ['工号', '姓名', '应发工资'] + ([extra[0]] if extra else [])
    lines = [','.join(header)]
    for employee in people:
        code, name = s.doc_people[employee]
        lines.append(','.join([code, name, '1200.50'] + ([extra[1]] if extra else [])))
    if unknown:
        lines.append('UNMAPPED-' + uuid4().hex + ',未识别人员,100.00' + (',未核对' if extra else ''))
    return ('\r\n'.join(lines) + '\r\n').encode('utf-8-sig')


async def upload(s, content, *, client=None, key=None, filename='原工资.csv', extra=None):
    s.doc_hashes.add(sha256(content).hexdigest())
    data = {'request_key': str(key or uuid4()), **(extra or {})}
    return await (client or s.doc_worker).post(BASE, data=data, files={'file': (filename, content, 'application/octet-stream')})


def assert_receipt(response):
    assert set(response.json()) == {'document_id', 'idempotent', 'status', 'message',
                                   'rows_available', 'original_available', 'payroll_integration'}
    assert response.json()['payroll_integration'] is False
    assert response.headers['cache-control'] == 'private, no-store'


def assert_source_added_only(s, before, after, response, content, *, key, filename='原工资.csv'):
    expected = deepcopy(before)
    blob_digest = sha256(content).hexdigest()
    blob = after['payroll_source_blob'][(blob_digest,)]
    assert blob == dict(digest=blob_digest, byte_count=len(content), content=content)
    document_id = UUID(response.json()['document_id'])
    document = after['payroll_source_document'][(document_id,)]
    assert (document['blob_digest'], document['original_name'], document['file_format'],
        document['request_key'], document['created_by']) == (blob_digest, filename, filename.split('.')[-1], key, s.uid)
    assert document['created_at'] is not None
    expected['payroll_source_blob'][(blob_digest,)] = blob
    expected['payroll_source_document'][(document_id,)] = document
    assert after == expected


@pytest.mark.asyncio
async def test_normal_registration_receipt_rows_download_and_retry_preserve_old_wages(document_api):
    s = document_api; content = csv_file(s); key = uuid4(); before = await state(s)
    registered = await upload(s, content, key=key)
    assert registered.status_code == 201, registered.text
    assert_receipt(registered)
    assert registered.json()['rows_available'] and registered.json()['original_available']
    after = await state(s)
    assert_source_added_only(s, before, after, registered, content, key=key)
    repeated = await upload(s, content, key=key)
    assert repeated.status_code == 201 and repeated.json()['idempotent'] is True
    assert repeated.json()['document_id'] == registered.json()['document_id']
    document = registered.json()['document_id']
    for path in [BASE, BASE + '/' + document]:
        response = await s.doc_worker.get(path)
        assert response.status_code == 200
        receipt = response.json()['items'][0] if path == BASE else response.json()
        assert receipt['document_id'] == document and 'original_name' not in receipt
    rows = await s.doc_worker.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 1, 'end_row': 2})
    assert rows.status_code == 200, rows.text
    values = [cell['value'] for row in rows.json()['rows'] for cell in row['cells']]
    assert values == ['工号', '姓名', '应发工资', *s.doc_people[s.people[1]], '1200.50']
    downloaded = await s.doc_worker.get(f'{BASE}/{document}/download')
    assert downloaded.status_code == 200 and downloaded.content == content
    assert downloaded.headers['content-disposition'] == 'attachment; filename="payroll-source.csv"'
    assert downloaded.headers['x-content-type-options'] == 'nosniff'
    assert await state(s) == after


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['no_read', 'hidden_amount', 'wrong_amount_context'])
async def test_actual_document_cannot_be_read_without_function_and_payroll_amount(document_api, mode):
    s = document_api; saved = await upload(s, csv_file(s)); assert saved.status_code == 201
    document = saved.json()['document_id']; before = await state(s)
    client = await role_client(s, permissions=['payroll:document_register'] if mode == 'no_read' else PERMISSIONS,
        policy={} if mode == 'hidden_amount' else {'payroll:view_amount': {'approval': 'visible'}}
        if mode == 'wrong_amount_context' else FULL)
    for suffix in ['', '/' + document, '/' + document + '/rows?sheet_index=0&start_row=1&end_row=2', '/' + document + '/download']:
        result = await client.get(BASE + suffix)
        assert result.status_code == 403
    assert await state(s) == before


@pytest.mark.asyncio
async def test_register_and_view_roles_are_separate_and_scoped_rows_do_not_grant_whole_file(document_api):
    s = document_api
    viewer = await role_client(s, permissions=['payroll:document_read'])
    before = await state(s)
    assert (await upload(s, csv_file(s), client=viewer)).status_code == 403
    assert await state(s) == before
    s.doc_worker = await role_client(s)
    content = csv_file(s, employees=[s.people[1], s.people[2]])
    saved = await upload(s, content); assert saved.status_code == 201
    document = saved.json()['document_id']
    department = await role_client(s, scope='dept')
    own_row = await department.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 2, 'end_row': 2})
    assert own_row.status_code == 200, own_row.text
    receipt = await department.get(f'{BASE}/{document}')
    assert receipt.status_code == 200
    assert receipt.json()['rows_available'] and not receipt.json()['original_available']
    both = await department.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 2, 'end_row': 3})
    assert both.status_code == 200 and both.json()['partial'] is True
    assert [row['row'] for row in both.json()['rows']] == [2]
    assert s.doc_people[s.people[2]][0] not in both.text and s.doc_people[s.people[2]][1] not in both.text
    for suffix in ['/rows?sheet_index=0&start_row=3&end_row=3', '/download']:
        denied = await department.get(BASE + '/' + document + suffix)
        assert denied.status_code == 404
    before = await state(s)
    assert (await upload(s, content, client=department)).status_code == 404
    assert await state(s) == before


@pytest.mark.asyncio
async def test_register_only_can_keep_own_file_without_getting_read_permission(document_api):
    s = document_api
    keeper = await role_client(s, permissions=['payroll:document_register'], scope='self')
    content = csv_file(s, employees=[s.people[0]])
    saved = await upload(s, content, client=keeper)
    assert saved.status_code == 201
    assert not saved.json()['rows_available'] and not saved.json()['original_available']
    document = saved.json()['document_id']
    assert (await keeper.get(f'{BASE}/{document}')).status_code == 403
    own_reader = await role_client(s, scope='self')
    downloaded = await own_reader.get(f'{BASE}/{document}/download')
    assert downloaded.status_code == 200 and downloaded.content == content
    before = await state(s)
    assert (await upload(s, csv_file(s), client=own_reader)).status_code == 404
    assert await state(s) == before


@pytest.mark.asyncio
async def test_real_multiple_roles_union_personnel_scope_without_extra_payroll_page_permission(document_api):
    s = document_api
    content = csv_file(s, employees=[s.people[1], s.people[2]])
    saved = await upload(s, content); assert saved.status_code == 201
    document = saved.json()['document_id']
    department = await role_client(s, scope='dept')
    assert (await department.get(f'{BASE}/{document}/download')).status_code == 404
    added_role = None
    try:
        created = await s.admin.post('/api/v1/rbac/roles', json=dict(
            code='docscope_' + uuid4().hex[:12], name='原件另一部门范围合成角色',
            data_scope_type='dept_custom', department_ids=[s.departments[1]],
            permission_codes=[], field_visibility={}))
        assert created.status_code == 201, created.text
        added_role = created.json()['id']
        assigned = await patch_user(s.admin, s.uid, {'role_ids': [s.rid, added_role]})
        assert assigned.status_code == 200, assigned.text
        union, logged = await s.login(); assert logged.status_code == 200
        me = await union.get('/api/v1/auth/me'); assert me.status_code == 200
        assert 'payroll:read' not in me.json()['permissions']
        downloaded = await union.get(f'{BASE}/{document}/download')
        assert downloaded.status_code == 200 and downloaded.content == content
    finally:
        if added_role is not None:
            async with s.factory() as db:
                await db.execute(delete(UserRole).where(UserRole.role_id == added_role))
                await db.execute(delete(RolePermission).where(RolePermission.role_id == added_role))
                await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id == added_role))
                await db.execute(delete(Role).where(Role.id == added_role))
                await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize('column,value,code,context', [
    ('银行账号', '6222000012345678', 'employee:view_bank', 'approval'),
    ('身份证号', '110101199001011234', 'employee:view_identity', 'personnel'),
    ('联系电话', '13800138000', 'employee:view_contact', 'personnel'),
    ('社保基数', '5000.00', 'insurance:view_base', 'insurance'),
    ('入职日期', '2025-01-01', 'employee:view_dates', 'personnel'),
])
async def test_sensitive_columns_need_their_existing_visible_setting(document_api, column, value, code, context):
    s = document_api; content = csv_file(s, extra=(column, value))
    saved = await upload(s, content); assert saved.status_code == 201, saved.text
    assert saved.json()['rows_available'] and not saved.json()['original_available']
    document = saved.json()['document_id']; before = await state(s)
    selected = await s.doc_worker.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 2, 'end_row': 2})
    assert selected.status_code == 200 and selected.json()['partial'] is True
    assert value not in selected.text
    denied = await s.doc_worker.get(f'{BASE}/{document}/download')
    assert denied.status_code == 403 and value not in denied.text
    if code == 'employee:view_identity':
        masked = await role_client(s, policy={**FULL, code: {context: 'masked'}})
        selected = await masked.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 2, 'end_row': 2})
        assert selected.status_code == 200 and value not in selected.text
        assert (await masked.get(f'{BASE}/{document}/download')).status_code == 403
    policy = {**FULL, code: {context: 'visible'}}
    allowed = await role_client(s, policy=policy)
    rows = await allowed.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 2, 'end_row': 2})
    assert rows.status_code == 200 and value in [cell['value'] for cell in rows.json()['rows'][0]['cells']]
    original = await allowed.get(f'{BASE}/{document}/download')
    assert original.status_code == 200 and original.content == content
    assert await state(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('unknown', ['employee', 'column'])
async def test_unidentified_content_is_kept_but_only_known_cells_are_visible(document_api, unknown):
    s = document_api
    content = csv_file(s, unknown=unknown == 'employee', extra=('其他未核字段', '未核内容') if unknown == 'column' else None)
    saved = await upload(s, content); assert saved.status_code == 201
    assert_receipt(saved)
    assert saved.json()['status'] == 'NEEDS_REVIEW'
    assert saved.json()['rows_available'] and not saved.json()['original_available']
    document = saved.json()['document_id']; before = await state(s)
    result = await s.doc_worker.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 1, 'end_row': 3})
    assert result.status_code == 200 and result.json()['partial'] is True
    assert 'UNMAPPED-' not in result.text and '未核内容' not in result.text
    assert [row['row'] for row in result.json()['rows']] == [1, 2]
    assert (await s.doc_worker.get(f'{BASE}/{document}/download')).status_code == 409
    assert await state(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('unclear', ['layout', 'encoding'])
async def test_unclear_layout_or_encoding_cannot_open_guessed_rows(document_api, unclear):
    s = document_api
    content = csv_file(s)
    if unclear == 'layout':
        content = content.decode('utf-8-sig').replace('工号', '员工', 1).encode('utf-8-sig')
    else:
        content = content.decode('utf-8-sig').encode('gb18030')
    saved = await upload(s, content); assert saved.status_code == 201
    assert not saved.json()['rows_available'] and not saved.json()['original_available']
    document = saved.json()['document_id']
    assert (await s.doc_worker.get(f'{BASE}/{document}/rows',
        params={'sheet_index': 0, 'start_row': 1, 'end_row': 2})).status_code == 409
    assert (await s.doc_worker.get(f'{BASE}/{document}/download')).status_code == 409


@pytest.mark.asyncio
async def test_completely_unrelated_reader_gets_no_receipt_or_cells(document_api):
    s = document_api; saved = await upload(s, csv_file(s)); assert saved.status_code == 201
    document = saved.json()['document_id']
    own = await role_client(s, scope='self')
    for suffix in ['', '/rows?sheet_index=0&start_row=1&end_row=2', '/download']:
        result = await own.get(BASE + '/' + document + suffix)
        assert result.status_code == 404
        assert s.doc_people[s.people[1]][0] not in result.text
    listing = await own.get(BASE)
    assert listing.status_code == 200 and listing.json()['items'] == []


@pytest.mark.asyncio
async def test_xlsx_comment_keeps_whole_file_closed_even_when_rows_are_known(document_api):
    s = document_api; book = Workbook(); sheet = book.active
    sheet.append(['工号', '姓名', '应发工资']); sheet.append([*s.doc_people[s.people[1]], 1200.50])
    sheet['C2'].comment = Comment('未核对的额外原文', '原经办')
    output = BytesIO(); book.save(output); book.close(); content = output.getvalue()
    saved = await upload(s, content, filename='原工资.xlsx'); assert saved.status_code == 201, saved.text
    assert saved.json()['rows_available'] and not saved.json()['original_available']
    document = saved.json()['document_id']
    rows = await s.doc_worker.get(f'{BASE}/{document}/rows', params={'sheet_index': 0, 'start_row': 2, 'end_row': 2})
    assert rows.status_code == 200 and '未核对的额外原文' not in rows.text
    assert (await s.doc_worker.get(f'{BASE}/{document}/download')).status_code == 409


@pytest.mark.asyncio
async def test_invalid_size_extra_scope_and_conflicting_retry_do_not_add_documents(document_api):
    s = document_api; before = await state(s)
    assert (await upload(s, b'')).status_code == 422
    assert (await upload(s, b'x' * (20 * 1024 * 1024 + 1))).status_code == 413
    assert (await upload(s, csv_file(s), extra={'employee_ids': str(s.people[1])})).status_code == 422
    assert await state(s) == before
    content = csv_file(s); key = uuid4()
    saved = await upload(s, content, key=key); assert saved.status_code == 201
    before = await state(s)
    conflict = await upload(s, content.replace(b'1200.50', b'1200.51'), key=key)
    assert conflict.status_code == 409
    assert await state(s) == before


@pytest.mark.asyncio
async def test_changed_original_bytes_are_not_returned(document_api):
    s = document_api; content = csv_file(s)
    saved = await upload(s, content); assert saved.status_code == 201
    document = saved.json()['document_id']; before = await state(s)
    digest = sha256(content).hexdigest()
    try:
        async with s.factory() as db:
            await db.execute(update(PayrollSourceBlob).where(PayrollSourceBlob.digest == digest)
                .values(content=content[:-1] + b'!'))
            await db.commit()
        for suffix in ['', '/rows?sheet_index=0&start_row=1&end_row=2', '/download']:
            result = await s.doc_worker.get(BASE + '/' + document + suffix)
            assert result.status_code == 409 and s.doc_people[s.people[1]][0] not in result.text
    finally:
        async with s.factory() as db:
            await db.execute(update(PayrollSourceBlob).where(PayrollSourceBlob.digest == digest).values(content=content))
            await db.commit()
    assert await state(s) == before


@pytest.mark.asyncio
async def test_many_employees_use_bounded_real_database_queries_for_registration_and_download(document_api):
    s = document_api
    prefix = 'DOC-' + uuid4().hex[:12]
    extra_ids = []
    engine = s.factory.kw['bind'].sync_engine
    parameter_counts = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        sql = statement.lower()
        if re.search(r'\bfrom\s+"?employee"?\b', sql) and re.search(r'\bin\s*\(', sql):
            parameter_counts.append(len(parameters))

    try:
        async with s.factory() as db:
            people = [Employee(employee_no=prefix + '-' + str(index), name='原件分组合成员工' + str(index),
                department_id=s.departments[0], status='active') for index in range(501)]
            db.add_all(people); await db.flush()
            extra_ids = [row.id for row in people]
            s.doc_people.update({row.id: (row.employee_no, row.name) for row in people})
            await db.commit()
        content = csv_file(s, employees=extra_ids)
        before = await state(s)
        event.listen(engine, 'before_cursor_execute', observe)
        key = uuid4()
        saved = await upload(s, content, key=key)
        assert saved.status_code == 201 and saved.json()['original_available'], saved.text
        original = await s.doc_worker.get(f'{BASE}/{saved.json()["document_id"]}/download')
        assert original.status_code == 200 and original.content == content
        assert parameter_counts and 500 in parameter_counts and max(parameter_counts) <= 500
        assert_source_added_only(s, before, await state(s), saved, content, key=key)
        print(json.dumps(dict(proof='PAYROLL_ORIGINAL_BOUNDED_SCOPE_SQL', employees=501,
            actual_queries=len(parameter_counts), maximum_parameters=max(parameter_counts),
            original_bytes_match=True)))
    finally:
        if event.contains(engine, 'before_cursor_execute', observe):
            event.remove(engine, 'before_cursor_execute', observe)
        if extra_ids:
            async with s.factory() as db:
                await db.execute(delete(Employee).where(Employee.id.in_(extra_ids)))
                await db.commit()


async def blob_wait(s, holder_pid, pending):
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text("SELECT pid, query FROM pg_stat_activity WHERE datname=current_database() "
                "AND wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))"), {'holder': holder_pid})).mappings().all()
        matched = [row['pid'] for row in rows if re.search(r'\binsert\s+into\s+"?payroll_source_blob"?\b', row['query'].lower())]
        if matched:
            assert not pending.done()
            return matched[0]
        if pending.done():
            raise AssertionError('登记没有实际等待原件唯一键，不能作为事务等待证据')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到原件唯一键真实等待')


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'permission', 'amount', 'scope', 'disabled', 'logout', 'actor_department', 'target_department'])
async def test_registration_rechecks_after_actual_blob_insert_wait(document_api, change):
    s = document_api; s.doc_worker = await role_client(s, scope='dept')
    content = csv_file(s); key = uuid4(); before = await state(s)
    sid = s.doc_worker.cookies.get('session_id'); assert sid
    probe = s.client(); probe.cookies.set('session_id', sid)
    holder = s.factory(); pending = None
    async with s.factory() as db:
        old_version = (await db.get(User, s.uid)).session_version
    try:
        await holder.begin()
        holder.add(PayrollSourceBlob(digest=sha256(content).hexdigest(), content=content, byte_count=len(content)))
        await holder.flush(); holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(upload(s, content, key=key))
        requester = await blob_wait(s, holder_pid, pending)
        if change in ('permission', 'scope'):
            result = await patch_role(s.admin, s.rid, {'permission_codes': ['payroll:document_read']}
                if change == 'permission' else {'data_scope_type': 'self'})
            assert result.status_code == 200
        elif change == 'amount':
            await role_client(s, policy={}, scope='dept')
        elif change == 'disabled':
            assert (await patch_user(s.admin, s.uid, {'status': 'disabled'})).status_code == 200
        elif change == 'logout':
            assert (await s.doc_worker.post('/api/v1/auth/logout')).status_code == 200
            assert not await s.redis.exists('session:' + sid)
        elif change in ('actor_department', 'target_department'):
            employee = s.people[0 if change == 'actor_department' else 1]
            result = await s.admin.post(f'/api/v1/hr/employees/{employee}/lifecycle', json={
                'action': 'transfer', 'effective_date': '2026-12-01', 'department_id': s.departments[1],
                'reason': '原件登记等待期间正常调动经办人'})
            assert result.status_code == 200, result.text
            async with s.factory() as db:
                assert (await db.get(User, s.uid)).session_version == old_version
        cookie = await probe.get('/api/v1/auth/me')
        assert cookie.status_code == (200 if change in ('none', 'actor_department', 'target_department') else 401)
        after_action = await state(s)
        await blob_wait(s, holder_pid, pending)
    finally:
        await holder.rollback(); await holder.close()
        if pending is not None:
            response = await asyncio.wait_for(pending, 30)
    after = await state(s)
    expected = 201 if change == 'none' else 404 if change in ('actor_department', 'target_department') else 401
    print(json.dumps(dict(proof='PAYROLL_ORIGINAL_REGISTER_WAIT', change=change, holder_pid=holder_pid,
        requester_pid=requester, original_cookie_status_before_release=cookie.status_code,
        same_database_wait=True, status=response.status_code, expected_status=expected,
        previous_records_unchanged=after == after_action)))
    assert response.status_code == expected
    if change == 'none':
        assert before == after_action
        assert_source_added_only(s, before, after, response, content, key=key)
    else:
        assert after == after_action
