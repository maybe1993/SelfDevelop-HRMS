"""考勤设置中的具体期间锁定。"""
from datetime import date
from hmac import compare_digest
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select
from app.api.deps import CurrentPrincipal, DbSession, NotFound, Forbidden
from app.api.auth import ApiError
from app.api.rule_versions import require_manager, _recheck_manager_write
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from app.services.attendance_locks import active
from app.services.employee_access import employee_access

router = APIRouter(prefix='/api/v1/attendance/settings/period-locks', tags=['period-locks'])


def out(row, events):
    own = [event for event in events if event.lock_id == row.id]
    return dict(id=row.id, name=row.name, start_date=str(row.start_date), end_date=str(row.end_date),
                employee_ids=row.employee_ids, reason=row.reason,
                state=own[-1].action, event_id=own[-1].id,
                closing_confirmed=own[-1].action == 'locked' and own[-1].closing_basis is not None,
                history=[dict(id=e.id, action=e.action, actor_id=e.actor_id, reason=e.reason,
                              closing_confirmed=e.action == 'locked' and e.closing_basis is not None,
                              at=e.created_at.isoformat()) for e in own])


class CreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    start_date: date
    end_date: date
    employee_ids: list[StrictInt] = Field(min_length=1, max_length=2000)
    reason: str = Field(min_length=1, max_length=300)
    preview_token: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class PreviewIn(BaseModel):
    employee_ids: list[StrictInt] = Field(min_length=1, max_length=2000)
    start_date: date
    end_date: date
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=200)


@router.post('/preview')
async def preview(payload: PreviewIn, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    if not principal.has_permission('attendance:calculate'):
        raise Forbidden('attendance:calculate')
    await (await employee_access(db, principal)).require_ids(db, payload.employee_ids)
    from app.services.attendance_closing_review import prepare
    try:
        result, _ = await prepare(db, payload.employee_ids, payload.start_date, payload.end_date)
    except ValueError as exc:
        raise ApiError('ATTENDANCE_CLOSING_REVIEW_REQUIRED', str(exc), 409) from None
    except (TypeError, KeyError, AttributeError):
        raise ApiError('ATTENDANCE_CLOSING_REVIEW_REQUIRED', '考勤依据不完整，请先核对排班、打卡和已批准申请', 409) from None
    offset = (payload.page-1)*payload.page_size
    result['rows'] = result['rows'][offset:offset+payload.page_size]
    return dict(result, page=payload.page, page_size=payload.page_size)


@router.get('')
async def listing(db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    rows = (await db.scalars(select(AttendanceLock).order_by(AttendanceLock.id.desc()))).all()
    events = (await db.scalars(select(AttendanceLockEvent).order_by(AttendanceLockEvent.id))).all()
    return [out(row, events) for row in rows]


@router.post('', status_code=201)
async def create(payload: CreateIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    if payload.end_date < payload.start_date or (payload.end_date - payload.start_date).days > 370:
        raise NotFound('锁定日期须按先后填写，单次最长 371 天')
    if not payload.name.strip() or not payload.reason.strip():
        raise NotFound('请填写锁定名称和原因')
    await lock_sources(db)
    ids = sorted(set(payload.employee_ids))
    await (await employee_access(db, principal)).require_ids(db, ids)
    if len((await db.scalars(select(Employee.id).where(Employee.id.in_(ids)))).all()) != len(ids):
        raise NotFound('选定员工不存在，请刷新后重试')
    for row, _ in await active(db):
        if set(ids).intersection(row.employee_ids) and payload.start_date <= row.end_date and payload.end_date >= row.start_date:
            raise ApiError('ATTENDANCE_LOCK_OVERLAP', '选定员工的日期已有锁定，请核对现有记录；本次未保存', 409)
    review = basis = None
    if payload.preview_token is not None:
        if not principal.has_permission('attendance:calculate'):
            raise Forbidden('attendance:calculate')
        from app.services.attendance_closing_review import prepare
        try:
            review, basis = await prepare(db, ids, payload.start_date, payload.end_date)
            if not review['complete'] or not compare_digest(review['preview_token'], payload.preview_token):
                raise ValueError('考勤资料或核对范围已变化，请重新核对；本次未锁定')
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ApiError('ATTENDANCE_CLOSING_REVIEW_REQUIRED', str(exc) if isinstance(exc, ValueError)
                           else '考勤依据不完整，请重新核对；本次未锁定', 409) from None
    try:
        async with db.begin_nested():
            row = AttendanceLock(name=payload.name.strip(), start_date=payload.start_date, end_date=payload.end_date,
                                 employee_ids=ids, created_by=principal.user_id, reason=payload.reason.strip())
            db.add(row)
            await db.flush()
            event = AttendanceLockEvent(lock_id=row.id, action='locked', actor_id=principal.user_id, reason=row.reason)
            db.add(event)
            if review is not None:
                await db.flush()
                from app.services.attendance_closing_execution import confirm
                await confirm(db, row, event, review, basis)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ApiError('ATTENDANCE_CLOSING_REVIEW_REQUIRED', str(exc) if isinstance(exc, ValueError)
                       else '核定依据不完整，请重新核对；本次未锁定', 409) from None
    await _recheck_manager_write(request, db, principal)
    await db.commit()
    return out(row, [event])


class UnlockIn(BaseModel):
    expected_event_id: StrictInt = Field(gt=0)
    reason: str = Field(min_length=1, max_length=300)


@router.post('/{lock_id}/unlock')
async def unlock(lock_id: int, payload: UnlockIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    if not payload.reason.strip():
        raise NotFound('请填写解锁原因')
    await lock_sources(db)
    row = await db.get(AttendanceLock, lock_id)
    if row is None:
        raise NotFound('锁定记录不存在')
    events = (await db.scalars(select(AttendanceLockEvent).where(
        AttendanceLockEvent.lock_id == lock_id).order_by(AttendanceLockEvent.id))).all()
    if events[-1].action == 'unlocked':
        await _recheck_manager_write(request, db, principal)
        return out(row, events)
    if events[-1].id != payload.expected_event_id:
        raise ApiError('ATTENDANCE_LOCK_CHANGED', '锁定记录已变化，请刷新后核对', 409)
    from app.services.attendance_closing_execution import reopen
    try:
        await reopen(db, row, events[-1])
    except ValueError as exc:
        raise ApiError('ATTENDANCE_CLOSING_REVIEW_REQUIRED', str(exc), 409) from None
    event = AttendanceLockEvent(lock_id=row.id, action='unlocked', actor_id=principal.user_id, reason=payload.reason.strip())
    db.add(event)
    await _recheck_manager_write(request, db, principal)
    await db.commit()
    return out(row, events + [event])
