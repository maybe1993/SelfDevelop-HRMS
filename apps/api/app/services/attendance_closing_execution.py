"""缺卡核定与原期间锁定同事务保存；原日报字段和工资不覆盖。"""
from datetime import date
import json
from sqlalchemy import select
from app.models.attendance import DailyAttendance
from app.services.attendance_closing_result import projected
from app.services.public_attendance_result import calculate as attendance_result
from app.services.rule_versions import digest

ALGORITHM = 'attendance-lock-closing-execution-v2'
DISPLAY_ONLY_FIELDS = {'actual_late_minutes', 'actual_early_leave_minutes'}
EXCLUDED = {'closing_result', 'closing_basis', 'created_at', 'updated_at'} | DISPLAY_ONLY_FIELDS


def source_state(row):
    values = {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name not in EXCLUDED}
    # 升级前的已锁日报没有这个字段；只有实际采用新算法的记录才留存这份依据。
    if values.get('normal_time_basis') is None:
        values.pop('normal_time_basis', None)
    return json.loads(json.dumps(values, default=str))


def employee_context(person):
    return dict(employee_id=person.id, hire_date=str(person.hire_date) if person.hire_date else None,
                leave_date=str(person.leave_date) if person.leave_date else None)


def proposal(row, evidence):
    day = evidence['source']
    value = projected(day)
    if value != evidence['projected_result']:
        raise ValueError('缺卡核定结果与核对内容不一致，请重新核对')
    entry = dict(day=day, tolerances=evidence['tolerances'], basis={})
    if 'alert_tolerances' in evidence:
        entry['alert_tolerances'] = evidence['alert_tolerances']
    effective, _ = attendance_result(row, entry)
    if day.get('elapsed_attendance') is not None:
        effective.update(day['elapsed_attendance'])
    # 缺卡仍保留，便于追溯；另列已确认的旷工分钟，不伪造打卡或出勤。
    effective.update(processing_kind='closing', absent_minutes=value['absent_minutes'],
                     pending_makeup_minutes=0, is_absent=value['is_absent'])
    if value['is_absent']:
        effective['exceptions'] = ','.join(filter(None, [effective['exceptions'], 'absent']))
    return effective


def invalid(row):
    result, proof = getattr(row,'closing_result',None), getattr(row,'closing_basis',None)
    if result is None and proof is None:
        return False
    try:
        return (proof['algorithm'] != ALGORITHM or proof['source'] != source_state(row)
                or type(proof['lock_id']) is not int or proof['lock_id'] <= 0
                or type(proof['event_id']) is not int or proof['event_id'] <= 0
                or proof['result'] != result or result != proposal(row, proof['evidence'])
                or proof['digest'] != digest({k: v for k, v in proof.items() if k != 'digest'}))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return True


async def binding_status(db, rows):
    """逐日核对原锁定仍生效、原事件留有相同依据及在职日期未变。"""
    from app.services.attendance_locks import active
    from app.models.system import Employee
    selected=[r for r in rows if getattr(r,'closing_result',None) is not None or getattr(r,'closing_basis',None) is not None]
    if not selected:return {}
    locks={lock.id:(lock,event) for lock,event in await active(db)}
    people={p.id:p for p in (await db.scalars(select(Employee).where(Employee.id.in_(
        {r.employee_id for r in selected})).execution_options(populate_existing=True))).all()}
    errors={}
    checked_events={}
    for row in selected:
        try:
            if invalid(row):raise ValueError()
            proof=row.closing_basis;lock,event=locks[proof['lock_id']]
            saved=event.closing_basis
            if event.id not in checked_events:
                valid=(saved['algorithm']==ALGORITHM and saved['digest']==digest({k:v for k,v in saved.items() if k!='digest'}))
                checked_events[event.id]=(valid,dict((x['daily_id'],x['digest']) for x in saved['rows']))
            valid,saved_rows=checked_events[event.id]
            if (event.id!=proof['event_id'] or row.employee_id not in lock.employee_ids
                    or not lock.start_date<=row.work_date<=lock.end_date
                    or not valid
                    or saved['preview_token']!=proof['preview_token']
                    or saved['review']['employees'][str(row.employee_id)]!=employee_context(people[row.employee_id])
                    or saved['review']['employees'][str(row.employee_id)]!=proof['employee']
                    or saved_rows.get(row.id)!=proof['digest']):
                raise ValueError()
        except (KeyError,TypeError,ValueError,AttributeError):
            errors[(row.employee_id,row.work_date)]='缺卡核定的锁定记录或人员资料已变化，请先核对并有原因解锁，重新计算后再锁定'
    return errors


async def confirm(db, lock, event, review, basis):
    """调用方持有资料闸门且已重做预览；先核对全部日期，再写新增字段。"""
    pending = []
    for evidence in basis['days']:
        row = await db.scalar(select(DailyAttendance).where(
            DailyAttendance.employee_id == evidence['employee_id'],
            DailyAttendance.work_date == date.fromisoformat(evidence['date']))
            .execution_options(populate_existing=True))
        expected = {k: v for k, v in evidence['original'].items() if k not in EXCLUDED}
        if row is None or row.closing_result is not None or row.closing_basis is not None or source_state(row) != expected:
            raise ValueError('原考勤已变化，请重新核对；本次未锁定')
        value = proposal(row, evidence)
        proof = dict(algorithm=ALGORITHM, lock_id=lock.id, event_id=event.id,
                     employee=basis['employees'][str(row.employee_id)],
                     preview_token=review['preview_token'], source=source_state(row),
                     evidence=evidence, result=value)
        proof['digest'] = digest(proof)
        pending.append((row, value, proof))
    event.closing_basis = dict(algorithm=ALGORITHM, preview_token=review['preview_token'],
        review=basis, rows=[dict(daily_id=r.id, digest=p['digest']) for r, _, p in pending])
    event.closing_basis = dict(event.closing_basis, digest=digest(event.closing_basis))
    for row, value, proof in pending:
        row.closing_result, row.closing_basis = value, proof


async def reopen(db, lock, event):
    """有原因解锁时仅清除本次核定的新增结果；原锁定事件及原日报保留。"""
    if event.closing_basis is None:
        return
    proof = event.closing_basis
    try:
        if proof['algorithm'] != ALGORITHM or proof['digest'] != digest({k: v for k, v in proof.items() if k != 'digest'}):
            raise ValueError()
        expected = {item['daily_id']: item['digest'] for item in proof['rows']}
        rows = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id.in_(lock.employee_ids),
            DailyAttendance.work_date.between(lock.start_date, lock.end_date))
            .execution_options(populate_existing=True))).all()
        bound = [r for r in rows if r.closing_basis is not None or r.closing_result is not None]
        if {r.id for r in bound} != set(expected):
            raise ValueError()
        for row in bound:
            if (invalid(row) or row.closing_basis['lock_id'] != lock.id
                    or row.closing_basis['event_id'] != event.id or row.closing_basis['digest'] != expected[row.id]):
                raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError('原锁定的核定依据无法核对，请联系管理员检查；本次未解锁') from None
    for row in bound:
        row.closing_result = row.closing_basis = None
