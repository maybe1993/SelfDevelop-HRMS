"""浏览器与设备报送共用的持久化入口；成功结果只在数据库提交后返回。"""
import hashlib,json
from sqlalchemy import select,text
from sqlalchemy.exc import IntegrityError
from app.api.auth import ApiError
from app.api.deps import NotFound
from app.core.attendance_timezones import AttendanceTimezoneError
from app.models.system import Employee
from app.models.attendance import PunchRecord,AttendanceImportBatch
from app.services.attendance_import import FieldMapping, ImportError, ImportResult, build_precheck_report, parse_date
from app.services.punch_source_time import latest_source_time, require_browser_import_source
from app.services.punch_time import (
    group_timezone_revision, load_group_timezones, parsed_punch_time, punch_identity, time_context_token,
)


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


async def check_import_scope(db, records, source_system, access):
    """用同一个员工范围核对预查和保存，空工号交给逐行格式检查。"""
    requested = {
        str(row['employee_no']).strip() for row in records
        if row.get('employee_no') is not None
    } - {''}
    stmt = select(Employee).where(Employee.status != 'left', Employee.employee_no.in_(requested))
    if access is not None:
        stmt = stmt.where(access.predicate())
    employees = {employee.employee_no: employee for employee in (await db.scalars(stmt))}
    if access is not None and not access.unrestricted and not requested.issubset(employees):
        raise NotFound('员工不存在或无权导入本次资料')

    external_ids = {str(row.get('external_id', '')).strip() for row in records}
    stmt = select(PunchRecord).where(
        PunchRecord.source_system == source_system, PunchRecord.external_id.in_(external_ids),
    )
    existing = {record.external_id: record for record in (await db.scalars(stmt))}
    if access is not None:
        await access.require_ids(db, [record.employee_id for record in existing.values()],
                                 '记录不存在或无权导入本次资料')
    return employees, existing


async def prepare_batch_times(db, records, mapping, employees, source_system):
    """预查与入库使用同一来源及排班日历史，旧的无时区组合沿用旧校验。"""
    policy = await latest_source_time(db, source_system)
    resolved_days = {}
    scratch = ImportResult(batch_no='time-context')
    for index, row in enumerate(records, 1):
        employee = employees.get(str(mapping.resolve(row, 'employee_no')).strip())
        day = parse_date(mapping.resolve(row, 'work_date'), 'work_date', index, scratch)
        if employee is not None and day is not None:
            resolved_days[index] = (employee.id, day)
    groups = await load_group_timezones(db, {employee_id for employee_id, _ in resolved_days.values()},
                                       max((day for _, day in resolved_days.values()), default=None))
    revisions = {(employee_id, day): group_timezone_revision(groups, employee_id, day)
                 for employee_id, day in set(resolved_days.values())}
    token = time_context_token(source_system, policy, revisions)
    validate = mapping if policy is None else FieldMapping(
        mapping.version, {key: value for key, value in mapping.mapping.items() if key != 'punch_minute'},
        tuple(key for key in mapping.required_fields if key != 'punch_minute'),
    )
    report = build_precheck_report(records, validate, set(employees))
    invalid = {err.row_number for err in report.errors}
    prepared = {}
    for index, (employee_id, day) in resolved_days.items():
        row = records[index - 1]
        needs_source_setup = policy is None and (revisions[employee_id, day] is not None
                                                 or row.get('source_time') not in (None, ''))
        if index in invalid and not needs_source_setup:
            continue
        try:
            minute, basis = await parsed_punch_time(db, employee_id=employee_id, work_date=day, row=row,
                                                   policy=policy, group_timezones=groups)
        except AttendanceTimezoneError as exc:
            external_id = mapping.resolve(row, 'external_id')
            report.add_error(ImportError(index, external_id, 'source_time', 'PUNCH_SOURCE_TIME_INVALID', str(exc)))
        else:
            prepared[index] = (employee_id, day, minute, basis)
    report.failed_rows = len({err.row_number for err in report.errors})
    return report, prepared, policy, token


async def persist_import(db,payload,mapping,*,access=None,submitted_by=None,authenticated_device=False,before_commit=None):
    if payload.source_system.strip().casefold()=='makeup_approval':
        raise ApiError('IMPORT_SOURCE_RESERVED','补卡审批来源由系统生成，请使用实际导入来源',422)
    if payload.mapping_version!='v1':raise ApiError('IMPORT_MAPPING_INVALID','暂不支持这个字段对应版本，请使用v1',422)
    if not payload.source_system.strip() or not payload.client_batch_no.strip():
        raise ApiError('IMPORT_INPUT_INVALID','来源和批次号不能为空',422)
    # 导入与计算先共用输入闸门，再按来源核对批次，避免检查和保存之间资料变化。
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    if before_commit is not None:
        await require_browser_import_source(db, payload.source_system)
    lock=int.from_bytes(hashlib.sha256(('hrms-punch-import:'+payload.source_system).encode()).digest()[:8], 'big',signed=True)
    await db.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':lock})
    employees, existing = await check_import_scope(db, payload.records, payload.source_system, access)
    # 只为显式的浏览器回调收集原可见范围内员工；坏行仍按原错误计数处理。
    referenced_employee_ids = ({employee.id for employee in employees.values()}
        | {row.employee_id for row in existing.values()}) if before_commit is not None else None
    prior=list((await db.execute(select(AttendanceImportBatch).where(
        AttendanceImportBatch.source_system==payload.source_system,
        AttendanceImportBatch.client_batch_no==payload.client_batch_no))).scalars())
    # 预检凭据只保护新保存，旧回执重放仍以原业务正文的指纹为准。
    fingerprint=canonical_hash(payload.model_dump(mode='json', exclude={'time_context_token'}))
    if prior:
        if len(prior)!=1:raise ApiError('IMPORT_BATCH_CONFLICT','这个批次号无法唯一核对，请换用新批次号',409)
        batch=prior[0]
        rows=list((await db.execute(select(PunchRecord).where(PunchRecord.import_batch_id==batch.id))).scalars())
        if access is not None:
            await access.require_ids(db,[r.employee_id for r in rows],'导入批次不存在或无权访问')
            if not access.unrestricted and (batch.failed_rows or batch.duplicate_rows or not rows or len(rows)!=batch.total_rows):
                raise NotFound('导入批次不存在或无权访问')
        if batch.request_hash is None or batch.request_hash!=fingerprint:
            raise ApiError('IMPORT_BATCH_CONFLICT','这个批次号已使用且内容无法一致核对，请使用新批次号',409)
        errors=json.loads(batch.errors or '[]')
        summary={}
        for err in errors:summary[err['code']]=summary.get(err['code'],0)+1
        if before_commit is not None:
            await before_commit(referenced_employee_ids | {row.employee_id for row in rows})
        return dict(batch_no=batch.batch_no,total_rows=batch.total_rows,success_rows=0,
                    duplicate_rows=batch.success_rows+batch.duplicate_rows,failed_rows=batch.failed_rows,
                    error_summary=summary,errors=errors,status='failed' if batch.failed_rows==batch.total_rows else ('partial' if batch.failed_rows else 'duplicate'))
    report, prepared, policy, token = await prepare_batch_times(db, payload.records, mapping, employees, payload.source_system)
    if before_commit is not None and (policy is not None or payload.time_context_token is not None):
        if payload.time_context_token != token:
            raise ApiError('IMPORT_TIME_CONTEXT_CHANGED', '打卡来源时间或员工排班日时区已变化，请先重新进行导入前检查。', 409)
    invalid={err.row_number for err in report.errors};candidates={};duplicate=0
    for index,row in enumerate(payload.records,1):
        if index in invalid:continue
        ext=str(row.get('external_id','')).strip()
        if not ext or len(ext)>128:
            report.add_error(ImportError(index,None,'external_id','FIELD_LENGTH_INVALID','记录编号不能为空且不能超过128个字符'));continue
        timing = prepared.get(index)
        if timing is None:continue
        employee_id, day, minute, basis = timing
        kind=str(row.get('punch_type') or 'punch_in').strip()
        values = punch_identity(employee_id, day, minute, kind, basis.occurred_at if basis else None)
        previous=existing.get(ext)
        if previous is not None:
            previous_values = punch_identity(previous.employee_id, previous.work_date, previous.punch_minute,
                                             previous.punch_type, previous.occurred_at)
            if previous.manually_corrected or previous_values != values:
                raise ApiError('IMPORT_RECORD_CONFLICT','已有打卡记录与本次内容不同或已人工修正，本批未保存，请先核对',409)
            duplicate+=1;continue
        if ext in candidates:
            if candidates[ext][0]!=values:raise ApiError('IMPORT_RECORD_CONFLICT','本批存在同编号不同内容的打卡，本批未保存，请先核对',409)
            duplicate+=1;continue
        candidates[ext]=(values,PunchRecord(employee_id=employee_id,work_date=day,punch_minute=minute,punch_type=kind,
            source_system=payload.source_system,external_id=ext,content_hash=canonical_hash([str(v) for v in values]),
            **(basis.record_fields() if basis else {})))
    errors=[err.to_dict() for err in report.errors];failed=len({e['row_number'] for e in errors})
    status='failed' if failed==len(payload.records) else ('partial' if failed else ('duplicate' if not candidates and duplicate else 'success'))
    from app.services.attendance_locks import protect
    for _, record in candidates.values():
        await protect(db, [record.employee_id], record.work_date, record.work_date, neighbors=True)
    batch=AttendanceImportBatch(batch_no='IMP-'+canonical_hash([payload.source_system,payload.client_batch_no]),
        source_system=payload.source_system,client_batch_no=payload.client_batch_no,mapping_version=payload.mapping_version,
        request_hash=fingerprint,status=status,total_rows=len(payload.records),success_rows=len(candidates),
        duplicate_rows=duplicate,failed_rows=failed,errors=json.dumps(errors,ensure_ascii=False),submitted_by=submitted_by,
        authenticated_device=authenticated_device)
    db.add(batch)
    try:
        await db.flush()
        for _,record in candidates.values():record.import_batch_id=batch.id;db.add(record)
        if before_commit is not None:
            await db.flush()
            await before_commit(referenced_employee_ids)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ApiError('IMPORT_STORAGE_CONFLICT','资料保存遇到冲突，本批未保存，请核对员工和记录后重试',409) from None
    return dict(batch_no=batch.batch_no,total_rows=len(payload.records),success_rows=len(candidates),duplicate_rows=duplicate,
                failed_rows=failed,error_summary={code:len(errs) for code,errs in report.errors_by_code.items()},errors=errors,status=status)
