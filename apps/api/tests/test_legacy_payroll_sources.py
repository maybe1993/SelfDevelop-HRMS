"""外部工资来源真实数据库检查；无HTTP新入口，不使用公司原始资料。"""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.models.legacy_payroll import (
    LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion,
)
from app.models.system import Employee
from app.models.payroll import PayrollTask, PayrollDetail, PayrollDetailItem, PayrollAdjustment, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.hr import SalaryProfile
from app.models.annual_payment import AnnualPaymentPlan, AnnualPayrollRecord, AnnualBalanceEvent
from app.models.annual_recovery import AnnualRecoveryRegistration, AnnualRecoveryEvent
from app.services import legacy_payroll_sources as service
from app.services.annual_opening_source_review import normalize_opening_sources, HEADER
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions


PROTECTED = (PayrollTask, PayrollDetail, PayrollDetailItem, PayrollAdjustment, TaxLedger,
    PayrollTaxInput, PayrollTaxPolicy, SalaryProfile, AnnualPaymentPlan, AnnualPayrollRecord,
    AnnualBalanceEvent, AnnualRecoveryRegistration, AnnualRecoveryEvent)


async def protected(s):
    async with s.factory() as db:
        result = {}
        for model in PROTECTED:
            keys = list(model.__table__.primary_key.columns)
            rows = (await db.scalars(select(model).order_by(*keys))).all()
            result[model.__tablename__] = [{column.name: deepcopy(getattr(row, column.name))
                for column in model.__table__.columns} for row in rows]
        return result


@pytest_asyncio.fixture
async def external_sources(payroll_transactions):
    s = payroll_transactions
    # 旧工资必须由正常锁定接口形成；新来源全程不得生成另一份假锁定工资。
    response = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
    assert response.status_code == 200
    s.lp_prefix = 'LP-' + uuid4().hex[:12]
    async with s.factory() as db:
        person = Employee(employee_no=s.lp_prefix, name='外部来源对应核对的另一合成员工',
            status='left', hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
        db.add(person); await db.commit(); s.lp_other = person.id
    s.lp_original = await protected(s)
    try:
        yield s
    finally:
        original_unchanged = await protected(s) == s.lp_original
        async with s.factory() as db:
            mappings = select(LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))
            wages = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(mappings))
            await db.execute(delete(LegacyPayrollWageVersion).where(LegacyPayrollWageVersion.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollWage).where(LegacyPayrollWage.mapping_id.in_(mappings)))
            await db.execute(delete(LegacyPayrollEmployeeVersion).where(LegacyPayrollEmployeeVersion.mapping_id.in_(mappings)))
            await db.execute(delete(LegacyPayrollEmployee).where(LegacyPayrollEmployee.id.in_(mappings)))
            await db.execute(delete(Employee).where(Employee.id == s.lp_other)); await db.commit()
        assert original_unchanged, '原工资、税费、计划及收退历史必须逐字段保持'


def payload(annual='150.00', period='2026-09', batch='first'):
    return dict(period=period, gross_income=str(Decimal('850.00') + Decimal(annual)),
        net_paid=str(Decimal('827.00') + Decimal(annual)),
        income_items=[dict(item_key=key, original_item_id=key, label=label, mapping_reference='原收入细项已核对',
            item_type='income', purpose=purpose, basis='pre_tax', amount=amount)
            for key, label, purpose, amount in [('regular', '原普通收入', 'regular', '850.00'),
                                               ('annual', '原集中年度收入', 'annual_concentrated', annual)]],
        income_tax='5.00', si_employee='10.00', hf_employee='8.00', tax_reference='原个税及个人缴费分别核对的凭据',
        mapping_reference='原工资单与本系统员工的核对依据', review_reference='合成HR原资料核对凭据',
        reason='已分别核对原税前收入、个税和个人缴费', import_batch=batch, no_annual_income=False)


async def mapping(s, *, target=None, suffix='', expected=None, key=None):
    async with s.factory() as db:
        row, replay = await service.save_employee_mapping(db, source_system=s.lp_prefix + suffix,
            employee_key='ORIGINAL-E1', employee_id=s.eid if target is None else target,
            mapping_reference='原工号与本系统员工明确对应', reason='核对原员工后保存对应关系',
            actor_id=s.aid, request_key=key or uuid4().hex, expected_digest=expected)
        await db.commit(); return row, replay


def wage_args(s, link, *, data=None, key=None, expected=None, wage_key='PAY-09', content=b'synthetic original payroll file', locator='第2行/员工原收入与税费'):
    return dict(mapping_id=link.mapping_id, mapping_digest=link.digest, wage_key=wage_key,
        payload=payload() if data is None else data, document_content=content,
        document_reference='受控合成资料/旧工资表.csv', locator=locator,
        actor_id=s.aid, request_key=key or uuid4().hex, expected_digest=expected)


async def wage(s, link, **options):
    async with s.factory() as db:
        row, replay = await service.save_external_wage(db, **wage_args(s, link, **options))
        await db.commit(); return row, replay


async def source_rows(s):
    async with s.factory() as db:
        result = {}
        mappings = select(LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))
        wages = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(mappings))
        for model in (LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion):
            condition = {LegacyPayrollEmployee: LegacyPayrollEmployee.id.in_(mappings),
                LegacyPayrollEmployeeVersion: LegacyPayrollEmployeeVersion.mapping_id.in_(mappings),
                LegacyPayrollWage: LegacyPayrollWage.mapping_id.in_(mappings),
                LegacyPayrollWageVersion: LegacyPayrollWageVersion.wage_id.in_(wages)}[model]
            rows = (await db.scalars(select(model).where(condition).order_by(model.id))).all()
            result[model.__tablename__] = [{c.name: deepcopy(getattr(row, c.name)) for c in model.__table__.columns} for row in rows]
        return result


@pytest.mark.asyncio
async def test_saved_external_identity_file_tax_and_income_roundtrip_without_native_payroll(external_sources):
    s = external_sources; link, replay = await mapping(s)
    assert not replay
    raw = payload(); original = deepcopy(raw)
    row, replay = await wage(s, link, data=raw)
    assert not replay and row.version == 1 and row.employee_id == s.eid
    async with s.factory() as db:
        value = await service.employee_history(db, s.eid, 2026)
        exported = await service.historical_wages_for_review(db, s.eid, 2026, '2026-11')
        bundle = await service.verified_historical_sources(db, s.eid, 2026, '2026-11')
    assert raw == original and value['kind'] == 'historical_import' and not value['creates_native_payroll']
    saved = value['wages'][0]
    assert saved['id'] == row.id and saved['current_for_review']
    assert saved['snapshot']['document']['digest'] == hashlib.sha256(b'synthetic original payroll file').hexdigest()
    assert saved['snapshot']['original_income']['gross_income'] == '1000.00'
    assert saved['snapshot']['original_tax']['income_tax'] == '5.00'
    assert saved['created_by'] == s.aid and saved['created_at'] and saved['digest'] == row.digest
    assert exported[0]['items'][0]['amount'] == '150.00' and exported[0]['items'][0]['original_item_id'] == 'annual'
    assert not {'task_id', 'detail_id', 'task_status', 'detail_status'} & exported[0].keys()
    inventory = [{**{key: deepcopy(exported[0][key]) for key in HEADER}, 'annual_item_keys': ['annual']}]
    assert set(bundle) == {'expected_wages', 'historical_wages'}
    assert bundle['expected_wages'] == inventory and bundle['historical_wages'] == exported
    reviewed = normalize_opening_sources(s.eid, 2026,
        dict(through_period='2026-11', paid_annual='150.00', pending_deductions=[]), inventory, [], exported)
    assert reviewed['paid_annual'] == '150.00' and reviewed['months'][0]['source_id'] == f'legacy-opening:{s.eid}:2026-09'
    assert await protected(s) == s.lp_original


@pytest.mark.asyncio
async def test_same_request_retries_and_new_batch_cannot_duplicate_original_wage(external_sources):
    s = external_sources; link, _ = await mapping(s, key='map-' + s.lp_prefix)
    again, replay = await mapping(s, key='map-' + s.lp_prefix)
    assert replay and again.id == link.id
    key = 'wage-' + s.lp_prefix; row, _ = await wage(s, link, key=key)
    before = await source_rows(s)
    again, replay = await wage(s, link, key=key)
    assert replay and again.id == row.id
    with pytest.raises(service.LegacyPayrollSourceError, match='已经保存|重复迁入'):
        await wage(s, link, data=payload(batch='another-batch'))
    with pytest.raises(service.LegacyPayrollSourceError, match='处理编号'):
        await wage(s, link, key=key, wage_key='DIFFERENT-PAY')
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_correction_appends_version_preserves_old_income_document_and_actor(external_sources):
    s = external_sources; link, _ = await mapping(s); first, _ = await wage(s, link, key='first-' + s.lp_prefix)
    original = deepcopy((await source_rows(s))['legacy_payroll_wage_version'][0])
    second, replay = await wage(s, link, data=payload('175.00'), expected=first.digest, content=b'corrected original payroll file')
    assert not replay and second.version == 2 and second.previous_digest == first.digest and second.wage_id == first.wage_id
    state = await source_rows(s)
    assert state['legacy_payroll_wage_version'][0] == original
    async with s.factory() as db:
        history = await service.employee_history(db, s.eid, 2026)
        exported = await service.historical_wages_for_review(db, s.eid, 2026, '2026-11')
    assert [row['current_for_review'] for row in history['wages']] == [False, True]
    assert exported[0]['items'][0]['amount'] == '175.00'
    with pytest.raises(service.LegacyPayrollSourceError, match='已经保存|更正'):
        await wage(s, link, data=payload('200.00'), expected=first.digest)


@pytest.mark.asyncio
async def test_employee_mapping_correction_pauses_old_wage_until_explicit_new_review(external_sources):
    s = external_sources; first_map, _ = await mapping(s); first, _ = await wage(s, first_map)
    second_map, _ = await mapping(s, target=s.lp_other, expected=first_map.digest)
    async with s.factory() as db:
        for eid in (s.eid, s.lp_other):
            with pytest.raises(service.LegacyPayrollSourceError, match='对应关系'):
                await service.historical_wages_for_review(db, eid, 2026, '2026-11')
    with pytest.raises(service.LegacyPayrollSourceError, match='对应关系已变化'):
        await wage(s, first_map, expected=first.digest)
    second, _ = await wage(s, second_map, expected=first.digest)
    async with s.factory() as db:
        old = await service.employee_history(db, s.eid, 2026)
        new = await service.employee_history(db, s.lp_other, 2026)
        exported = await service.historical_wages_for_review(db, s.lp_other, 2026, '2026-11')
    assert [row['id'] for row in old['wages']] == [first.id] and not old['wages'][0]['current_for_review']
    assert [row['id'] for row in new['wages']] == [second.id]
    assert all(row['employee_id'] == s.eid for row in old['wages'])
    assert exported[0]['employee_id'] == s.lp_other and second.previous_digest == first.digest


@pytest.mark.asyncio
async def test_explicit_same_original_identity_cannot_be_imported_through_another_system(external_sources):
    s = external_sources; first_map, _ = await mapping(s); row, _ = await wage(s, first_map)
    alias, _ = await mapping(s, suffix='-alias')
    async with s.factory() as db:
        root = await db.get(LegacyPayrollWage, row.wage_id); identity = deepcopy(root.original_identity)
    before = await source_rows(s)
    async with s.factory() as db:
        with pytest.raises(service.LegacyPayrollSourceError, match='同一原工资已有'):
            await service.save_external_wage(db, **wage_args(s, alias, wage_key='ALIAS-PAY'), original_identity=identity)
        await db.rollback()
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_same_file_row_cannot_change_identity_but_different_rows_remain_separate(external_sources):
    s = external_sources; link, _ = await mapping(s); first, _ = await wage(s, link)
    other, _ = await mapping(s, suffix='-second')
    before = await source_rows(s)
    with pytest.raises(service.LegacyPayrollSourceError, match='同一原文件和行定位'):
        await wage(s, other, wage_key='CHANGED-IDENTITY')
    assert await source_rows(s) == before
    second, _ = await wage(s, other, wage_key='ANOTHER-REAL-PAY', locator='第3行/另一份真实原工资')
    assert second.wage_id != first.wage_id and second.document_key != first.document_key


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', ['float', 'missing_tax', 'duplicate_item', 'gross_mismatch', 'no_annual_claim', 'missing_month', 'empty_file', 'hash_only'])
async def test_incomplete_external_records_never_default_to_zero_or_write_partial_rows(external_sources, bad):
    s = external_sources; link, _ = await mapping(s); data = payload()
    if bad == 'float': data['income_items'][1]['amount'] = 150.0
    elif bad == 'missing_tax': data.pop('income_tax')
    elif bad == 'duplicate_item': data['income_items'].append(deepcopy(data['income_items'][1]))
    elif bad == 'gross_mismatch': data['gross_income'] = '2000.00'
    elif bad == 'no_annual_claim': data['no_annual_income'] = True
    elif bad == 'missing_month': data['period'] = ''
    before = await source_rows(s)
    content = b'' if bad == 'empty_file' else 'a' * 64 if bad == 'hash_only' else b'synthetic original payroll file'
    with pytest.raises(service.LegacyPayrollSourceError): await wage(s, link, data=data, content=content)
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_no_annual_income_and_year_boundary_are_explicit_not_missing_history(external_sources):
    s = external_sources; link, _ = await mapping(s); data = payload()
    data['income_items'] = data['income_items'][:1]; data['gross_income'] = '850.00'; data['net_paid'] = '827.00'; data['no_annual_income'] = True
    await wage(s, link, data=data)
    async with s.factory() as db:
        rows = await service.historical_wages_for_review(db, s.eid, 2026, '2026-11')
        assert len(rows) == 1 and rows[0]['no_annual_income'] and rows[0]['items'] == []
        assert await service.historical_wages_for_review(db, s.eid, 2026, '2025-12') == []
        assert await service.historical_wages_for_review(db, s.eid, 2027, '2027-11') == []


@pytest.mark.asyncio
@pytest.mark.parametrize('target', ['mapping', 'wage', 'document', 'amount_column'])
async def test_changed_saved_mapping_income_or_file_digest_refuses_read(external_sources, target):
    s = external_sources; link, _ = await mapping(s); row, _ = await wage(s, link)
    async with s.factory() as db:
        if target == 'mapping':
            stored = await db.get(LegacyPayrollEmployeeVersion, link.id); stored.reason = '未经另存的改变'
        elif target == 'amount_column':
            stored = await db.get(LegacyPayrollWageVersion, row.id); stored.annual_income = Decimal('999.00')
        else:
            stored = await db.get(LegacyPayrollWageVersion, row.id); changed = deepcopy(stored.snapshot)
            if target == 'wage': changed['original_income']['gross_income'] = '1.00'
            else: changed['document']['digest'] = '0' * 64
            stored.snapshot = changed
        await db.commit()
    async with s.factory() as db:
        with pytest.raises(service.LegacyPayrollSourceError, match='无法完整核对'):
            await service.employee_history(db, s.eid, 2026)


@pytest.mark.asyncio
async def test_caller_rollback_removes_both_mapping_and_wage_without_touching_native_wages(external_sources):
    s = external_sources; before = await source_rows(s)
    async with s.factory() as db:
        link, _ = await service.save_employee_mapping(db, source_system=s.lp_prefix,
            employee_key='ROLLBACK-E', employee_id=s.eid, mapping_reference='合成对应依据', reason='事务整体回撤对照',
            actor_id=s.aid, request_key=uuid4().hex)
        await service.save_external_wage(db, **wage_args(s, link))
        await db.rollback()
    assert await source_rows(s) == before and await protected(s) == s.lp_original


@pytest.mark.asyncio
async def test_two_real_connections_wait_then_only_one_old_source_correction_saves(external_sources):
    s = external_sources; link, _ = await mapping(s); initial, _ = await wage(s, link)
    holder = s.factory(); pending = []; pids = []
    async def correct(amount):
        async with s.factory() as db:
            pids.append(await db.scalar(text('SELECT pg_backend_pid()')))
            try:
                row, _ = await service.save_external_wage(db, **wage_args(s, link,
                    data=payload(amount), expected=initial.digest))
                await db.commit(); return row.version
            except service.LegacyPayrollSourceError:
                await db.rollback(); return 'stale'
    try:
        await holder.begin(); await service.lock_sources(holder)
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = [asyncio.create_task(correct(amount)) for amount in ('175.00', '200.00')]
        observed = False
        for _ in range(400):
            async with s.factory() as db:
                waiting = await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                    "AND pid=ANY(:pids) AND wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))"),
                    {'pids': pids, 'holder': pid}) if len(pids) == 2 else 0
            if waiting == 2:
                observed = True; break
            await asyncio.sleep(.025)
        assert observed and all(not task.done() for task in pending)
        await holder.rollback()
        results = await asyncio.wait_for(asyncio.gather(*pending), 30)
        assert results.count(2) == results.count('stale') == 1
        async with s.factory() as db:
            history = await service.employee_history(db, s.eid, 2026)
        assert [row['version'] for row in history['wages']] == [1, 2]
        assert history['wages'][0]['digest'] == initial.digest
    finally:
        await holder.rollback(); await holder.close()
        for task in pending:
            if not task.done(): task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_review_read_keeps_one_source_version_until_its_transaction_finishes(external_sources):
    s = external_sources; link, _ = await mapping(s); first, _ = await wage(s, link)
    reader = s.factory(); pending = None; pids = []
    async def correct():
        async with s.factory() as db:
            pids.append(await db.scalar(text('SELECT pg_backend_pid()')))
            row, _ = await service.save_external_wage(db, **wage_args(s, link,
                data=payload('175.00'), expected=first.digest))
            await db.commit(); return row.id
    try:
        await reader.begin()
        original = await service.verified_historical_sources(reader, s.eid, 2026, '2026-11')
        reader_pid = await reader.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(correct()); observed = False
        for _ in range(400):
            async with s.factory() as db:
                waiting = await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                    "AND pid=ANY(:pids) AND wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))"),
                    {'pids': pids, 'holder': reader_pid}) if pids else 0
            if waiting:
                observed = True; break
            await asyncio.sleep(.025)
        assert observed and not pending.done()
        assert await service.verified_historical_sources(reader, s.eid, 2026, '2026-11') == original
        await reader.rollback()
        assert await asyncio.wait_for(pending, 30) != first.id
        async with s.factory() as db:
            latest = await service.verified_historical_sources(db, s.eid, 2026, '2026-11')
        assert latest['historical_wages'][0]['items'][0]['amount'] == '175.00'
    finally:
        await reader.rollback(); await reader.close()
        if pending is not None:
            if not pending.done(): pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_database_itself_preserves_raw_and_canonical_identity_uniqueness(external_sources):
    s = external_sources; link, _ = await mapping(s); row, _ = await wage(s, link)
    alias, _ = await mapping(s, suffix='-alias')
    before = await source_rows(s)
    async with s.factory() as db:
        root = await db.get(LegacyPayrollWage, row.wage_id)
        canonical_identity, canonical_key = deepcopy(root.original_identity), root.canonical_key
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(LegacyPayrollEmployee(source_system=s.lp_prefix, employee_key='ORIGINAL-E1'))
                await db.flush()
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(LegacyPayrollWage(mapping_id=alias.mapping_id, wage_key='NEW-NAME',
                    original_identity=canonical_identity, canonical_key=canonical_key))
                await db.flush()
        await db.rollback()
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_explicit_saved_reference_reads_original_after_correction_but_cannot_reuse_it_as_current(external_sources):
    s = external_sources; link, _ = await mapping(s); first, _ = await wage(s, link)
    async with s.factory() as db:
        original = await service.verified_historical_sources(db, s.eid, 2026, '2026-11')
        refs = await service.external_source_references(db, s.eid, 2026, '2026-11')
        saved, current = await service.historical_sources_by_reference(db, s.eid, 2026, '2026-11', refs, require_current=True)
    assert saved == original and current and refs[0]['version_id'] == first.id
    second, _ = await wage(s, link, data=payload('175.00'), expected=first.digest)
    async with s.factory() as db:
        saved, current = await service.historical_sources_by_reference(db, s.eid, 2026, '2026-11', refs)
        latest_refs = await service.external_source_references(db, s.eid, 2026, '2026-11')
        with pytest.raises(service.LegacyPayrollSourceChanged):
            await service.historical_sources_by_reference(db, s.eid, 2026, '2026-11', refs, require_current=True)
    assert not current and saved == original and latest_refs[0]['version_id'] == second.id


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', ['signature', 'mapping_signature', 'foreign_employee', 'duplicate', 'omitted', 'wrong_year', 'wrong_month'])
async def test_reference_claims_do_not_replace_actual_database_source_checks(external_sources, bad):
    s = external_sources; link, _ = await mapping(s); await wage(s, link)
    async with s.factory() as db:
        refs = await service.external_source_references(db, s.eid, 2026, '2026-11')
    before = await source_rows(s); employee, year, through = s.eid, 2026, '2026-11'
    if bad == 'signature': refs[0]['digest'] = '0' * 64
    elif bad == 'mapping_signature': refs[0]['mapping_digest'] = '0' * 64
    elif bad == 'foreign_employee': employee = s.lp_other
    elif bad == 'duplicate': refs.append(deepcopy(refs[0]))
    elif bad == 'omitted': refs = []
    elif bad == 'wrong_year': year, through = 2027, '2027-11'
    else: through = '2026-08'
    async with s.factory() as db:
        with pytest.raises(service.LegacyPayrollSourceError):
            await service.historical_sources_by_reference(db, employee, year, through, refs, require_current=True)
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_new_zero_annual_wage_must_not_be_omitted_from_current_complete_reference_set(external_sources):
    s = external_sources; link, _ = await mapping(s); await wage(s, link)
    async with s.factory() as db:
        refs = await service.external_source_references(db, s.eid, 2026, '2026-11')
    zero = payload(period='2026-10'); zero['income_items'] = zero['income_items'][:1]
    zero.update(gross_income='850.00', net_paid='827.00', no_annual_income=True)
    await wage(s, link, data=zero, wage_key='PAY-10', locator='第3行/另一月份完整原工资')
    async with s.factory() as db:
        old, current = await service.historical_sources_by_reference(db, s.eid, 2026, '2026-11', refs)
        assert not current and len(old['historical_wages']) == 1
        with pytest.raises(service.LegacyPayrollSourceChanged):
            await service.historical_sources_by_reference(db, s.eid, 2026, '2026-11', refs, require_current=True)
        complete = await service.verified_historical_sources(db, s.eid, 2026, '2026-11')
    assert len(complete['expected_wages']) == 2 and complete['historical_wages'][1]['no_annual_income']
