"""每次只读取一段，同一事务内核对整份文件并保存一个导入批次。"""
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from itertools import islice

from sqlalchemy import insert, select, text, update

from app.api.attendance import DEFAULT_MAPPING, _recheck_browser_import
from app.api.auth import ApiError
from app.api.deps import NotFound
from app.core.attendance_timezones import AttendanceTimezoneError
from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.punch_file import PunchFileChunk
from app.models.system import Employee
from app.services import attendance_locks
from app.services.attendance_freshness import lock_sources
from app.services.attendance_import import FieldMapping, ImportError, build_precheck_report, parse_date
from app.services.employee_access import employee_access
from app.services.punch_import import canonical_hash
from app.services.punch_source_time import existing_source, latest_source_time, require_browser_import_source, supported_name
from app.services.punch_time import group_timezone_revision, load_group_timezones, parsed_punch_time, punch_identity, time_context_token

CHUNK_SIZE = 1000
ACTUAL_TIME_MAPPING = FieldMapping(
    version=DEFAULT_MAPPING.version,
    mapping={field: column for field, column in DEFAULT_MAPPING.mapping.items() if field != 'punch_minute'},
    required_fields=tuple(field for field in DEFAULT_MAPPING.required_fields if field != 'punch_minute'),
)


def conflict(message):
    return ApiError('IMPORT_FILE_CONFLICT', message, 409)


async def require_file_source(db, source):
    if not supported_name(source):
        raise ApiError('IMPORT_SOURCE_INVALID', '请选用已登记的实际打卡来源；审批补卡由系统登记。', 422)
    await require_browser_import_source(db, source)
    if not await existing_source(db, source):
        raise ApiError('IMPORT_SOURCE_UNKNOWN', '未找到这个打卡来源，请先在考勤设置中核对。', 422)


async def scope_check(db, access, ids, unknown):
    if unknown and not access.unrestricted:
        raise NotFound('员工不存在或无权查看本次资料')
    ids = list(ids)
    for offset in range(0, len(ids), CHUNK_SIZE):
        await access.require_ids(db, ids[offset:offset + CHUNK_SIZE], '员工不存在或无权查看本次资料')


async def existing_records(db, source, ext_ids):
    # 每个编号只按来源和编号的唯一索引查一次。即使已有大量同来源记录，也不用逐段扫整批。
    query = text("""
        SELECT found.* FROM unnest(CAST(:ids AS text[])) AS wanted(external_id)
        CROSS JOIN LATERAL (
            SELECT p.external_id, p.employee_id, p.work_date, p.punch_minute, p.punch_type,
                   p.occurred_at, p.manually_corrected
            FROM punch_record AS p
            WHERE p.source_system = :source AND p.external_id = wanted.external_id
            LIMIT 1
        ) AS found
    """)
    rows = await db.execute(query, {'ids': list(ext_ids), 'source': source})
    return {row.external_id: row for row in rows}


async def write_records(db, batch_id, source, candidates):
    entries = iter(candidates.items())
    while group := list(islice(entries, CHUNK_SIZE)):
        rows = []
        for ext, (identity, basis) in group:
            employee, day, minute, kind = identity[:4]
            rows.append(dict(employee_id=employee, work_date=day, punch_minute=minute, punch_type=kind,
                             source_system=source, external_id=ext, import_batch_id=batch_id,
                             content_hash=canonical_hash([str(v) for v in identity]),
                             **(basis.record_fields() if basis else {})))
        await db.execute(insert(PunchRecord), rows)


async def process_file(request, db, principal, file, *, save):
    await lock_sources(db)
    await require_file_source(db, file.source_system)
    policy = await latest_source_time(db, file.source_system)
    access = await employee_access(db, principal)
    employees = dict((await db.execute(select(Employee.employee_no, Employee.id).where(
        Employee.status != 'left', access.predicate()))).all())
    known = set(employees)
    lock_windows = defaultdict(list)
    for lock, _ in await attendance_locks.active(db):
        window = lock.start_date.toordinal() - 1, lock.end_date.toordinal() + 1
        for employee_id in lock.employee_ids:
            lock_windows[employee_id].append(window)
    days_to_check = defaultdict(set)
    used, referenced, errors = {}, set(), []
    histories, loaded, revisions = {}, set(), {}
    effective_contexts = {None: {}}
    normalized_times = hashlib.sha256()
    uses_actual_time = policy is not None
    unknown, duplicate, inserted, failed, last_line = False, 0, 0, 0, 0
    chunk_count = (file.total_rows + CHUNK_SIZE - 1) // CHUNK_SIZE
    for number in range(1, chunk_count + 1):
        rows = await db.scalar(select(PunchFileChunk.rows).where(
            PunchFileChunk.file_id == file.id, PunchFileChunk.chunk_no == number))
        if rows is None:
            raise conflict('文件还没有传完，请继续上传')
        if rows[0]['row_number'] <= last_line:
            raise conflict('文件各段的原行号重复或顺序有误，请重新选择原文件')
        last_line = rows[-1]['row_number']
        records = [item['record'] for item in rows]
        employee_numbers = {str(row.get('employee_no', '')).strip() for row in records}
        file_ids = {employees[value] for value in employee_numbers if value in employees}
        unknown |= not employee_numbers <= known
        ext_ids = {str(r.get('external_id', '')).strip() for r in records}
        existing = await existing_records(db, file.source_system, ext_ids)
        current_ids = file_ids | {row.employee_id for row in existing.values()}
        await scope_check(db, access, current_ids, unknown)
        referenced.update(current_ids)

        missing = file_ids - loaded
        if missing:
            # 同一文件的分段可能跨月且不按日期排序，每名员工只批量读一次历史。
            fetched = await load_group_timezones(db, missing, date.max)
            histories.update(fetched)
            for employee_id, versions in fetched.items():
                for version in versions:
                    effective_contexts[version.id] = {employee_id: (version,)}
            loaded.update(missing)
        chunk_actual = policy is not None or any(row.get('source_time') not in (None, '') for row in records)
        uses_actual_time |= chunk_actual
        mapping = ACTUAL_TIME_MAPPING if chunk_actual else DEFAULT_MAPPING
        report = build_precheck_report(records, mapping, known)
        invalid = {e.row_number for e in report.errors}
        for index, row in enumerate(records, 1):
            if index in invalid:
                continue
            ext = str(row['external_id']).strip()
            if not ext or len(ext) > 128:
                report.add_error(ImportError(index, None, 'external_id', 'FIELD_LENGTH_INVALID',
                                             '记录编号不能为空且不能超过128个字符'))
                invalid.add(index)
                continue
            employee = employees[str(row['employee_no']).strip()]
            day = parse_date(row['work_date'], 'work_date', index, report)
            key = (employee, day)
            if key not in revisions:
                revisions[key] = group_timezone_revision(histories, employee, day)
            revision = revisions[key]
            uses_actual_time |= revision is not None
            try:
                minute, basis = await parsed_punch_time(db, employee_id=employee, work_date=day,
                    row=row, policy=policy, group_timezones=effective_contexts[revision])
            except AttendanceTimezoneError as error:
                report.add_error(ImportError(index, ext, 'source_time', 'PUNCH_SOURCE_TIME_INVALID', str(error)))
                invalid.add(index)
                continue
            if not -(2**31) <= minute < 2**31:
                report.add_error(ImportError(index, ext, 'punch_minute', 'NUMBER_INVALID', '打卡时间无法识别，请核对'))
                invalid.add(index)
                continue
            kind = str(row.get('punch_type') or 'punch_in')
            identity = punch_identity(employee, day, minute, kind, basis.occurred_at if basis else None)
            if basis is not None:
                normalized_times.update(canonical_hash([str(value) for value in identity]).encode('ascii'))
            old = existing.get(ext)
            if old is not None:
                previous = punch_identity(old.employee_id, old.work_date, old.punch_minute, old.punch_type, old.occurred_at)
                if old.manually_corrected or identity != previous:
                    raise conflict('已有同编号的打卡内容不同或已人工更正，整份文件未保存，请先核对')
                duplicate += 1
                continue
            if ext in used:
                if used[ext][0] != identity:
                    raise conflict('文件里同一记录编号对应不同打卡，整份文件未保存，请先核对')
                duplicate += 1
                continue
            used[ext] = identity, basis
            inserted += 1
            if employee in lock_windows:
                ordinal = day.toordinal()
                if any(first <= ordinal <= last for first, last in lock_windows[employee]):
                    days_to_check[day].add(employee)
        failed += len(invalid)
        for err in report.errors:
            detail = err.to_dict()
            detail['row_number'] = rows[err.row_number - 1]['row_number']
            errors.append(detail)
    for day, ids in days_to_check.items():
        await attendance_locks.protect(db, ids, day, day, neighbors=True)
    time_token = time_context_token(file.source_system, policy, revisions)
    snapshot = canonical_hash([time_token, normalized_times.hexdigest()])
    status = ('failed' if failed == file.total_rows else 'partial' if failed
              else 'duplicate' if not inserted and duplicate else 'success')
    result = dict(total_rows=file.total_rows, success_rows=inserted, duplicate_rows=duplicate, failed_rows=failed,
                  status=status, errors=errors, error_summary=dict(Counter(err['code'] for err in errors)),
                  _time_snapshot=snapshot)
    if save:
        preview_snapshot = (file.report or {}).get('_time_snapshot')
        if (preview_snapshot is None and uses_actual_time) or (preview_snapshot is not None and preview_snapshot != snapshot):
            raise conflict('打卡来源或生效时区已有变化，请重新预查整份文件后再保存')
        batch = AttendanceImportBatch(
            batch_no='IMP-' + canonical_hash(['browser_file', file.id]),
            client_batch_no='file-' + file.id, source_system=file.source_system, mapping_version='v1',
            submitted_by=principal.employee_id, request_hash=canonical_hash([file.file_sha256, file.mapping_sha256]),
            total_rows=file.total_rows, success_rows=inserted, duplicate_rows=duplicate, failed_rows=failed,
            status=status, errors=json.dumps(errors, ensure_ascii=False),
        )
        db.add(batch)
        await db.flush()
        await write_records(db, batch.id, file.source_system, used)
        result['batch_no'] = batch.batch_no
        await db.execute(update(PunchFileChunk).where(PunchFileChunk.file_id == file.id).values(rows=None))
    # 账号及员工范围在保存前重新核对；幂等重试从原回执读取。
    await _recheck_browser_import(request, db, principal, [])
    await scope_check(db, await employee_access(db, principal), referenced, unknown)
    file.scope_ids, file.needs_company = sorted(referenced), unknown
    file.report, file.state = result, 'completed' if save else 'ready'
