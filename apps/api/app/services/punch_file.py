"""每次只读取一段，同一事务内核对整份文件并保存一个导入批次。"""
import json
from collections import Counter, defaultdict
from itertools import islice

from sqlalchemy import insert, select, text, update
from app.api.attendance import DEFAULT_MAPPING, _recheck_browser_import
from app.api.auth import ApiError
from app.api.deps import NotFound
from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.punch_file import PunchFileChunk
from app.models.system import Employee
from app.services import attendance_locks
from app.services.attendance_freshness import lock_sources
from app.services.attendance_import import ImportError, build_precheck_report, parse_date, parse_time_minute
from app.services.employee_access import employee_access
from app.services.punch_import import canonical_hash


CHUNK_SIZE = 1000


def conflict(message):
    return ApiError('IMPORT_FILE_CONFLICT', message, 409)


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
            SELECT p.external_id, p.employee_id, p.work_date, p.punch_minute, p.punch_type, p.manually_corrected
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
        for ext, values in group:
            employee, day, minute, kind = values
            rows.append(dict(employee_id=employee, work_date=day, punch_minute=minute, punch_type=kind,
                             source_system=source, external_id=ext, import_batch_id=batch_id,
                             content_hash=canonical_hash([str(v) for v in values])))
        await db.execute(insert(PunchRecord), rows)


async def process_file(request, db, principal, file, *, save):
    await lock_sources(db)
    access = await employee_access(db, principal)
    employees = dict((await db.execute(select(Employee.employee_no, Employee.id).where(
        Employee.status != 'left', access.predicate()))).all())
    known = set(employees)
    batch = None
    if save:
        batch = AttendanceImportBatch(
            batch_no='IMP-' + canonical_hash(['browser_file', file.id]),
            client_batch_no='file-' + file.id, source_system=file.source_system, mapping_version='v1',
            submitted_by=principal.employee_id, request_hash=canonical_hash([file.file_sha256, file.mapping_sha256]),
        )
        db.add(batch)
        await db.flush()
    locks = await attendance_locks.active(db)
    locked_employees = {eid for lock, _ in locks for eid in lock.employee_ids}
    days_to_check = defaultdict(set)
    used, referenced, errors = {}, set(), []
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
        report = build_precheck_report(records, DEFAULT_MAPPING, known)
        invalid = {e.row_number for e in report.errors}
        ext_ids = {str(r.get('external_id', '')).strip() for r in records}
        existing = await existing_records(db, file.source_system, ext_ids)
        current_ids = {p.employee_id for p in existing.values()}
        for index, row in enumerate(records, 1):
            employee = employees.get(str(row.get('employee_no', '')).strip())
            if employee is None:
                unknown = True
            else:
                current_ids.add(employee)
            if index in invalid:
                continue
            ext = str(row['external_id']).strip()
            if not ext or len(ext) > 128:
                report.add_error(ImportError(index, None, 'external_id', 'FIELD_LENGTH_INVALID',
                                             '记录编号不能为空且不能超过128个字符'))
                invalid.add(index)
                continue
            day = parse_date(row['work_date'], 'work_date', index, report)
            minute = parse_time_minute(row['punch_minute'], 'punch_minute', index, report)
            if employee is None:
                report.add_error(ImportError(index, ext, 'employee_no', 'REQUIRED_FIELD_MISSING', '请填写员工工号'))
                invalid.add(index)
                continue
            if not -(2**31) <= minute < 2**31:
                report.add_error(ImportError(index, ext, 'punch_minute', 'NUMBER_INVALID', '打卡时间无法识别，请核对'))
                invalid.add(index)
                continue
            kind = str(row.get('punch_type') or 'punch_in')
            values = (employee, day, minute, kind)
            old = existing.get(ext)
            if old is not None:
                if old.manually_corrected or values != (old.employee_id, old.work_date, old.punch_minute, old.punch_type):
                    # 先核对原记录范围，不向范围外的账号披露冲突。
                    await scope_check(db, access, current_ids, unknown)
                    raise conflict('已有同编号的打卡内容不同或已人工更正，整份文件未保存，请先核对')
                duplicate += 1
                continue
            if ext in used:
                if used[ext] != values:
                    raise conflict('文件里同一记录编号对应不同打卡，整份文件未保存，请先核对')
                duplicate += 1
                continue
            used[ext] = values
            inserted += 1
            if employee in locked_employees:
                days_to_check[day].add(employee)
        await scope_check(db, access, current_ids, unknown)
        referenced.update(current_ids)
        failed += len(invalid)
        for err in report.errors:
            detail = err.to_dict()
            detail['row_number'] = rows[err.row_number - 1]['row_number']
            errors.append(detail)
    for day, ids in days_to_check.items():
        await attendance_locks.protect(db, ids, day, day, neighbors=True)
    status = ('failed' if failed == file.total_rows else 'partial' if failed
              else 'duplicate' if not inserted and duplicate else 'success')
    result = dict(total_rows=file.total_rows, success_rows=inserted, duplicate_rows=duplicate, failed_rows=failed,
                  status=status, errors=errors, error_summary=dict(Counter(err['code'] for err in errors)))
    if save:
        await write_records(db, batch.id, file.source_system, used)
        result['batch_no'] = batch.batch_no
        batch.total_rows, batch.success_rows = file.total_rows, inserted
        batch.duplicate_rows, batch.failed_rows = duplicate, failed
        batch.status, batch.errors = status, json.dumps(errors, ensure_ascii=False)
        await db.execute(update(PunchFileChunk).where(PunchFileChunk.file_id == file.id).values(rows=None))
    # 复用小批保存前的账号核对；员工名单分段，避免数据库参数数量限制。
    await _recheck_browser_import(request, db, principal, [])
    await scope_check(db, await employee_access(db, principal), referenced, unknown)
    file.scope_ids, file.needs_company = sorted(referenced), unknown
    file.report, file.state = result, 'completed' if save else 'ready'
