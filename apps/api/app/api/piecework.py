"""HR提交计件资料、他人审核；功能权限和员工范围分别核对。"""
from contextlib import contextmanager
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.piecework import PieceworkSheet, PieceworkVersion, PieceworkReview
from app.models.system import Employee, User
from app.core.login_access import current_login
from app.services.attendance_freshness import lock_sources, lock_employees
from app.services.employee_access import employee_access
from app.services.piecework import (
    PieceworkError, checked_period, check_employment, clean_text,
    check_version, check_review, latest_version, require_editable, review_of, version_payload,
)
from app.services.piecework_prices import can_read_version, priced_lines, same_submission
from app.services.rule_versions import digest
from app.services.field_visibility import piecework_management_view, require_visible

router = APIRouter(prefix='/api/v1/payroll/piecework', tags=['payroll'])
READ = 'payroll:piecework_read'
WRITE = 'payroll:piecework_write'
REVIEW = 'payroll:piecework_review'


async def _recheck_piecework_write(request, db, principal, employee_ids, permission, versions=()):
    # 先完成整批SQL和外键等待；原有输入闸、员工锁顺序保持。
    await db.flush()
    # 先消化当前办理人的User行等待，再读取Redis，避免拿旧会话跨过等待。
    await db.scalar(select(User.id).where(User.id == principal.user_id).with_for_update())
    await current_login(request, db, lock=True)
    if not principal.has_permission(permission):
        raise Forbidden(permission)
    require_visible(principal, 'payroll:view_amount', 'piecework')
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    access = await employee_access(db, principal)
    await access.require_ids(db, employee_ids)
    if any(not can_read_version(access, eid, v) for eid, v in versions):
        raise NotFound('计件资料不存在或无权访问')


@contextmanager
def checked():
    try:
        yield
    except PieceworkError as exc:
        raise ApiError('PIECEWORK_REVIEW_REQUIRED', str(exc), status=409) from None


def require_read(principal):
    if not any(principal.has_permission(p) for p in (READ, WRITE, REVIEW)):
        raise Forbidden(READ)


class Entry(BaseModel):
    employee_id: int = Field(gt=0, strict=True)
    expected_version_id: int | None = Field(default=None, gt=0, strict=True)
    lines: list[dict] = Field(min_length=1, max_length=200)


class BatchCreate(BaseModel):
    request_id: UUID
    period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    source_type: Literal['manual', 'import']
    reason: str = Field(min_length=1, max_length=500)
    entries: list[Entry] = Field(min_length=1, max_length=200)


class ReviewCreate(BaseModel):
    action: Literal['approved', 'rejected']
    reason: str = Field(min_length=1, max_length=500)


def version_view(row, review, *, lines=False, latest=True):
    check_version(row)
    if review is not None:
        check_review(row, review)
    result = dict(id=row.id, sheet_id=row.sheet_id, version=row.version, created_by=row.created_by,
        source_type=row.source_type, reason=row.reason, amount=format(row.amount, '.2f'),
        status=(review.action if review else 'pending'), is_latest=latest,
        created_at=row.created_at.isoformat(),
        review=None if review is None else dict(id=review.id, action=review.action,
            actor_id=review.actor_id, reason=review.reason, created_at=review.created_at.isoformat()))
    if lines:
        result['lines'] = row.lines
    return result


@router.get('/sheets')
async def sheets(db: DbSession, principal: CurrentPrincipal,
                 period: str = Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$'), employee_id: int | None = None,
                 page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100)):
    require_read(principal)
    with checked():
        checked_period(period)
        access = await employee_access(db, principal)
        conditions = [PieceworkSheet.period == period, PieceworkSheet.employee_id.in_(access.employee_ids())]
        if employee_id is not None:
            await access.employee(db, employee_id)
            conditions.append(PieceworkSheet.employee_id == employee_id)
        total = (await db.scalar(select(func.count(PieceworkSheet.id)).where(*conditions)))
        rows = (await db.execute(select(PieceworkSheet, Employee).join(Employee, Employee.id == PieceworkSheet.employee_id)
            .where(*conditions).order_by(PieceworkSheet.id).offset((page-1)*page_size).limit(page_size))).all()
        items = []
        for sheet, employee in rows:
            version = await latest_version(db, sheet.id)
            if version is None:
                raise PieceworkError('计件资料不完整，请联系HR核对原提交记录')
            review = await review_of(db, version.id)
            view = version_view(version, review)
            if not can_read_version(access, employee.id, version):
                view.update(amount='***', reason='***', review=None, amounts_hidden=True)
            items.append(dict(employee_id=sheet.employee_id, employee_no=employee.employee_no,
                employee_name=employee.name, period=sheet.period, **view))
        return piecework_management_view(dict(total=total, items=items), principal)


@router.post('/batches', status_code=201)
async def create_batch(payload: BatchCreate, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission(WRITE):
        raise Forbidden(WRITE)
    require_visible(principal, 'payroll:view_amount', 'piecework')
    with checked():
        checked_period(payload.period)
        reason = clean_text(payload.reason, '提交说明', 500)
        ids = [e.employee_id for e in payload.entries]
        if len(ids) != len(set(ids)):
            raise PieceworkError('同一批中每位员工只能出现一次，请先合并该员工的项目明细')
        if sum(len(e.lines) for e in payload.entries) > 2000:
            raise PieceworkError('单批明细最多2000条，请分批录入')
        entries = {e.employee_id: e for e in payload.entries}
        await lock_sources(db)
        access = await employee_access(db, principal)
        await access.require_ids(db, ids)
        employees = await lock_employees(db, ids)
        from app.services.payroll_attendance_periods import attendance_windows
        try:
            windows = await attendance_windows(db, ids, payload.period)
        except ValueError as exc:
            raise PieceworkError(str(exc)) from None
        for employee in employees:
            check_employment(employee, payload.period, window=windows[employee.id])
        by_employee = {employee.id: employee for employee in employees}
        prefix = str(payload.request_id) + ':'
        previous = (await db.scalars(select(PieceworkVersion).where(PieceworkVersion.request_key.startswith(prefix)))).all()
        versions = []
        if previous:
            expected_keys = {prefix + str(eid) for eid in ids}
            if {v.request_key for v in previous} != expected_keys:
                raise PieceworkError('本次提交编号已使用，请重新打开表单后再提交')
            for v in previous:
                check_version(v)
                sheet = await db.get(PieceworkSheet, v.sheet_id)
                if sheet is None or sheet.employee_id not in entries or v.request_key != prefix+str(sheet.employee_id):
                    raise PieceworkError('原提交记录无法完整核对，请联系HR检查')
                if not can_read_version(access, sheet.employee_id, v):
                    raise NotFound('计件资料不存在或无权访问')
                versions.append((sheet.employee_id, v))
                entry = entries[sheet.employee_id]
                if (v.created_by != principal.user_id or sheet.period != payload.period or not same_submission(entry.lines, v.lines)
                        or v.reason != reason or v.source_type != payload.source_type
                        or v.previous_version_id != entry.expected_version_id):
                    raise PieceworkError('本次提交编号已使用，不能用来保存不同的资料，请重新打开表单')
            await _recheck_piecework_write(request, db, principal, ids, WRITE, versions)
            return dict(unchanged=True, version_ids=[v.id for v in previous], message='这批资料已提交，本次没有重复录入。')
        for eid in ids:
            await require_editable(db, eid, payload.period)
        created = []
        for entry in payload.entries:
            sheet = (await db.scalars(select(PieceworkSheet).where(PieceworkSheet.employee_id == entry.employee_id,
                PieceworkSheet.period == payload.period))).one_or_none()
            if sheet is None:
                sheet = PieceworkSheet(employee_id=entry.employee_id, period=payload.period)
                db.add(sheet); await db.flush()
            latest = await latest_version(db, sheet.id)
            if latest and not can_read_version(access, entry.employee_id, latest):
                raise NotFound('计件资料不存在或无权访问')
            if entry.expected_version_id != (latest.id if latest else None):
                raise PieceworkError('这位员工本月的计件资料已有变化，请重新读取最新提交后再更正；本批未保存')
            lines, amount = await priced_lines(db, by_employee[entry.employee_id], payload.period,
                                               windows[entry.employee_id], entry.lines, access)
            row = PieceworkVersion(sheet_id=sheet.id, version=latest.version+1 if latest else 1,
                previous_version_id=latest.id if latest else None,
                request_key=prefix+str(entry.employee_id), created_by=principal.user_id,
                source_type=payload.source_type, reason=reason, lines=lines, amount=amount)
            if latest:
                versions.append((entry.employee_id, latest))
            versions.append((entry.employee_id, row))
            row.digest = digest(version_payload(row))
            db.add(row); await db.flush(); created.append(row.id)
        await _recheck_piecework_write(request, db, principal, ids, WRITE, versions)
        await db.commit()
        return dict(unchanged=False, version_ids=created,
                    message=f'已提交{len(created)}位员工的计件资料，请由另一位薪资专员审核后再用于试算。')


@router.get('/versions/{version_id}')
async def version_detail(version_id: int, db: DbSession, principal: CurrentPrincipal):
    require_read(principal)
    with checked():
        row = await db.get(PieceworkVersion, version_id)
        if row is None:
            raise NotFound('计件资料不存在或无权访问')
        access = await employee_access(db, principal)
        sheet = await access.record(db, PieceworkSheet, row.sheet_id, '计件资料不存在或无权访问')
        latest = await latest_version(db, sheet.id)
        if not can_read_version(access, sheet.employee_id, row):
            raise NotFound('计件资料不存在或无权访问')
        employee = await db.get(Employee, sheet.employee_id)
        return piecework_management_view(dict(employee_id=employee.id, employee_name=employee.name, employee_no=employee.employee_no,
                    period=sheet.period, **version_view(row, await review_of(db, row.id), lines=True, latest=row.id == latest.id)), principal)


@router.get('/sheets/{sheet_id}/versions')
async def versions(sheet_id: int, db: DbSession, principal: CurrentPrincipal,
                   page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    require_read(principal)
    with checked():
        access = await employee_access(db, principal)
        sheet = await access.record(db, PieceworkSheet, sheet_id, '计件资料不存在或无权访问')
        latest = await latest_version(db, sheet.id)
        total = await db.scalar(select(func.count(PieceworkVersion.id)).where(PieceworkVersion.sheet_id == sheet.id))
        rows = (await db.scalars(select(PieceworkVersion).where(PieceworkVersion.sheet_id == sheet.id)
            .order_by(PieceworkVersion.version.desc()).offset((page-1)*page_size).limit(page_size))).all()
        if any(not can_read_version(access, sheet.employee_id, v) for v in rows):
            raise NotFound('计件资料不存在或无权访问')
        return piecework_management_view(dict(total=total, items=[version_view(v, await review_of(db, v.id), latest=v.id == latest.id) for v in rows]), principal)


@router.post('/versions/{version_id}/review')
async def review_version(version_id: int, payload: ReviewCreate, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission(REVIEW):
        raise Forbidden(REVIEW)
    require_visible(principal, 'payroll:view_amount', 'piecework')
    with checked():
        reason = clean_text(payload.reason, '审核说明', 500)
        await lock_sources(db)
        version = await db.get(PieceworkVersion, version_id)
        if version is None:
            raise NotFound('计件资料不存在或无权访问')
        sheet = await (await employee_access(db, principal)).record(db, PieceworkSheet, version.sheet_id,
                                                                  '计件资料不存在或无权访问')
        await lock_employees(db, [sheet.employee_id])
        check_version(version)
        if not can_read_version(await employee_access(db, principal), sheet.employee_id, version):
            raise NotFound('计件资料不存在或无权访问')
        if version.created_by == principal.user_id:
            raise PieceworkError('不能审核自己提交的计件资料，请交由另一位有审核权限的薪资专员处理')
        if (await latest_version(db, sheet.id)).id != version.id:
            raise PieceworkError('这份资料已有更新，请重新打开最新提交后再审核')
        previous = await review_of(db, version.id)
        if previous:
            check_review(version, previous)
            if previous.actor_id == principal.user_id and previous.action == payload.action and previous.reason == reason:
                await _recheck_piecework_write(request, db, principal, [sheet.employee_id], REVIEW, [(sheet.employee_id, version)])
                return dict(unchanged=True, message='此前已完成这次审核，本次未重复处理。')
            raise PieceworkError('这份资料已经处理，请刷新后查看审核记录')
        await require_editable(db, sheet.employee_id, sheet.period)
        if payload.action == 'approved' and any('price_id' in line for line in version.lines):
            from app.services.payroll_attendance_periods import attendance_windows
            try:
                window = (await attendance_windows(db, [sheet.employee_id], sheet.period))[sheet.employee_id]
            except ValueError as exc:
                raise PieceworkError(str(exc)) from None
            employee = await db.get(Employee, sheet.employee_id)
            raw = [{key: value for key, value in line.items() if key not in ('amount', 'price_period', 'price_scope')}
                   for line in version.lines]
            await priced_lines(db, employee, sheet.period, window, raw, await employee_access(db, principal))
        row = PieceworkReview(version_id=version.id, actor_id=principal.user_id, action=payload.action,
                              reason=reason, version_digest=version.digest)
        db.add(row)
        await _recheck_piecework_write(request, db, principal, [sheet.employee_id], REVIEW, [(sheet.employee_id, version)])
        await db.commit()
        return dict(unchanged=False, message='审核已通过，可用于工资试算。' if payload.action == 'approved'
                    else '已退回计件资料，请录入人更正后重新提交。')


@router.get('/my')
async def my_piecework(db: DbSession, principal: CurrentPrincipal,
                       period: str = Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')):
    if not principal.has_permission('portal:access') or principal.employee_id is None:
        raise Forbidden('portal:access', '请先开通员工中心并关联本人档案')
    with checked():
        checked_period(period)
        sheet = (await db.scalars(select(PieceworkSheet).where(PieceworkSheet.employee_id == principal.employee_id,
            PieceworkSheet.period == period))).one_or_none()
        if sheet is None:
            return dict(period=period, item=None)
        version = await latest_version(db, sheet.id)
        if version is None:
            raise PieceworkError('本月计件资料尚不完整，请联系HR核对')
        # 员工只读本人提交数量和审核结论，不开放管理接口或其他员工选择。
        view = version_view(version, await review_of(db, version.id), lines=True)
        view.pop('created_by', None)
        if view['review']:
            view['review'].pop('actor_id', None)
        return dict(period=period, item=view)
