"""W8 员工端自助 API。

移动端优先的员工自助通道。所有端点**数据范围强制本人**：
- 不接受 employee_id 参数，一律从会话的 employee_id 取
- 未关联员工的账号统一 Forbidden（有可读指引）

覆盖员工端页面：
- 我的考勤（月度汇总 + 日明细）
- 我的申请（请假/加班/补卡：发起 + 我的记录 + 待我审批）
- 我的合同（到期倒计时）
- 我的培训（我的报名记录）
（本人工资条由 payroll.py 提供。）
"""
from __future__ import annotations

from calendar import monthrange
import json
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4, uuid5, NAMESPACE_URL

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import DBAPIError

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.approval import (
    FlowActionLog,
    FlowInstance,
    FlowNodeInstance,
    FlowTemplate,
    FlowTemplateVersion,
)
from app.models.attendance import DailyAttendance, PunchRecord
from app.models.hr import Contract
from app.models.system import Employee, User
from app.services import training_reservations as seats
from app.services.approval_template import BUSINESS_TYPE_LABELS
from app.services.approval_due_reminders import due_reminder_schedule
from app.models.training import (
    ExamPaper,
    ExamQuestion,
    TrainingCourse,
    TrainingEnrollment,
    TrainingReservation,
    TrainingExamAttempt,
    TrainingPlan,
)
from app.api.auth import ApiError
from app.api.leave_actions import apply_leave_usage
from app.services.leave_usage import LeaveUsageError
from app.services.request_contract import SCHEMAS, RESERVED, normalize_detail, reject_reserved, payload_hash, retry_key, lock_key
from app.services.approval_flow import can_transition, next_status
from app.services.approval_visibility import approval_row_view, require_approval_contents

router = APIRouter(prefix="/api/v1/my", tags=["employee-portal"])


async def _commit_request_write(request: Request, db: DbSession, principal: CurrentPrincipal):
    """业务等待后复核原登录；账号忙时整单回撤，避免新增反序等待。"""
    await db.flush()
    try:
        # 先完成当前账号的实际取锁，再读Redis，不能先读会话后等待账号。
        await db.execute(text('LOCK TABLE "app_user" IN ROW SHARE MODE NOWAIT'))
        await db.execute(select(User.id).where(User.id == principal.user_id).with_for_update(nowait=True))
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        await db.rollback()
        raise ApiError('ACCOUNT_BUSY', '账号资料正在更新，请稍后重试，本次未保存', status=409) from None
    await current_login(request, db, lock=True)
    await db.commit()


async def _finish_advance(db, inst, result, *, salary_approver_id=None):
    from app.services.approval_completion import finish_advance, CompletionError
    try:
        if inst.business_type == 'salary_adjust':
            return await finish_advance(db, inst, result, salary_approver_id=salary_approver_id)
        else:
            return await finish_advance(db, inst, result)
    except (CompletionError, LeaveUsageError) as exc:
        await db.rollback()
        raise ApiError("APPROVAL_NOT_APPLIED", str(exc), status=409)


async def _capture_contract(db, inst):
    if inst.business_type == 'contract':
        from app.services.contract_approval import capture, CompletionError
        try:
            await capture(db, inst)
        except CompletionError as exc:
            raise ApiError('CONTRACT_REQUEST_INVALID', str(exc), status=409) from None


async def _capture_salary_adjust(db, inst):
    if inst.business_type == 'salary_adjust':
        from app.services.salary_adjust_approval import capture, CompletionError
        try:
            await capture(db, inst)
        except CompletionError as exc:
            raise ApiError('SALARY_ADJUST_INVALID', str(exc), status=409) from None


async def _check_overtime_cap(db,emp,detail,*,instance_id=None,old_form=None):
    from app.services.overtime_cap import check,reduction
    shortened=False
    if old_form is not None:
        # 只认可系统保存且仍能核对内容摘要的原时段，不能靠客户端声称“缩短”。
        from app.services.overtime_cap_preview import request_detail
        user=await db.get(User,old_form.applicant_id,populate_existing=True)
        try:
            before,_=request_detail(old_form,user)
            shortened=reduction(before,detail)
        except (ValueError,TypeError,KeyError,AttributeError):
            shortened=False
    try:
        return await check(db,emp,detail,exclude_instance_id=instance_id,allow_reduction=shortened)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        await db.rollback()
        message=str(exc) if isinstance(exc,ValueError) else '加班上限依据无法核对，请联系HR；本次未保存'
        raise ApiError('OVERTIME_CAP_BLOCKED',message,status=409) from None


async def _capture_makeup_target(db, inst):
    from app.services.approval_completion import CompletionError
    from app.services.makeup_completion import capture_target
    try:
        await capture_target(db, inst)
    except CompletionError as exc:
        await db.rollback()
        raise ApiError("MAKEUP_TARGET_INVALID", str(exc), status=409) from exc


def _portal_employee_id(principal: CurrentPrincipal) -> int:
    """员工自助的统一前置：有 portal:access 权限 + 会话关联员工。

    权限先行：没有 portal:access 的账号（无论是否关联员工）
    一律拒绝——员工中心是受控入口，不是"登录就能看"。
    数据范围由 employee_id 决定，不由参数决定——这是员工端
    与管理端 API 的本质区别。
    """
    if not principal.has_permission("portal:access"):
        raise Forbidden(
            "portal:access",
            "当前账号没有员工中心访问权限。"
            "请联系管理员在角色管理中开通。",
        )
    if principal.employee_id is None:
        raise Forbidden(
            "portal:access",
            "当前账号未关联员工，无法使用员工自助功能。请联系 HR 在人事档案中关联。",
        )
    return principal.employee_id


async def _require_employee(db: DbSession, principal: CurrentPrincipal) -> Employee:
    emp = await db.get(Employee, _portal_employee_id(principal))
    if emp is None:
        raise NotFound("员工档案不存在")
    return emp


async def _request_list_employee_id(db: DbSession, request: Request, principal: CurrentPrincipal) -> int:
    employee_id = _portal_employee_id(principal)
    # 申请列表只用员工编号。当前请求的登录查询已读过这份员工关联。
    if getattr(request.state, 'login_employee', None) == (
        principal.user_id, principal.session_version, employee_id,
    ):
        return employee_id
    if await db.get(Employee, employee_id) is None:
        raise NotFound("员工档案不存在")
    return employee_id


# ---------- 我的考勤 ----------

def _attendance_month(period: str) -> tuple[date, date]:
    try:
        year, month = map(int, period.split('-'))
        return date(year, month, 1), date(year, month, monthrange(year, month)[1])
    except ValueError:
        raise ApiError('INVALID_PERIOD', '请选择有效的考勤月份。', status=422) from None


@router.get('/attendance/calendar')
async def my_attendance_calendar(db: DbSession, principal: CurrentPrincipal,
                                 period: str = Query(pattern=r'^\d{4}-\d{2}$')) -> dict:
    from app.models.attendance import AttendanceSpecial, LeaveRecord

    employee = await _require_employee(db, principal)
    start, end = _attendance_month(period)
    punches = await db.execute(select(PunchRecord.work_date, PunchRecord.punch_type, PunchRecord.punch_minute,
                                      PunchRecord.local_timezone, PunchRecord.occurred_at)
        .where(PunchRecord.employee_id == employee.id, PunchRecord.work_date.between(start, end),
               PunchRecord.effective()).order_by(PunchRecord.work_date, PunchRecord.punch_minute, PunchRecord.id))

    async def approved_intervals(model, *extra):
        rows = await db.execute(select(model.start_date, model.end_date, model.start_minute, model.end_minute)
            .where(model.employee_id == employee.id, model.status == 'approved', model.start_date <= end,
                   model.end_date >= start, *extra).order_by(model.start_date, model.start_minute, model.id))
        return [dict(row) for row in rows.mappings()]

    return {'period': period, 'punches': [{key: value for key, value in row.items() if value is not None}
                                         for row in punches.mappings()],
            'leave': await approved_intervals(LeaveRecord),
            'overtime': await approved_intervals(AttendanceSpecial, AttendanceSpecial.special_type == 'overtime')}


@router.get("/attendance/summary", response_model=dict)
async def my_attendance_summary(
    db: DbSession, principal: CurrentPrincipal,
    period: str = Query(pattern=r"^\d{4}-\d{2}$"),
) -> dict:
    emp = await _require_employee(db, principal)
    start, end = _attendance_month(period)

    from app.services.attendance_freshness import status
    rows,pending = await status(db, [emp.id], start, end)
    rows = sorted(rows, key=lambda row: row.work_date)
    from app.services.exempt_attendance_result import display
    from app.services.attendance_punctuality import measured_totals, presentation
    from app.services.payroll_overtime_compensation import verified_compensation_views
    compensation_views = await verified_compensation_views(db, rows)
    attendance_values=[display(r) for r in rows]
    ot_minutes = (
        sum(r.workday_ot_minutes or 0 for r in rows)
        + sum(r.restday_ot_minutes or 0 for r in rows)
        + sum(r.holiday_ot_minutes or 0 for r in rows)
    )
    late_minutes = sum(r['late_minutes'] or 0 for r in attendance_values)
    early_minutes = sum(r['early_leave_minutes'] or 0 for r in attendance_values)
    days = [presentation(row) for row in rows]
    absent_days = sum(1 for r in attendance_values if r['is_absent'])
    missing = sum(1 for r in attendance_values if r['is_missing_punch'])
    worked_days = sum(1 for r in attendance_values if (r['actual_minutes'] or 0) > 0)

    from app.services.attendance_locks import employee_periods
    locked_periods = await employee_periods(db, emp.id, start, end)
    from app.models.attendance import AttendanceShift, ShiftSchedule
    schedule = (await db.execute(select(ShiftSchedule.work_date, AttendanceShift.id.label('shift_id'),
        AttendanceShift.name.label('shift_name'), AttendanceShift.start_minute, AttendanceShift.end_minute,
        AttendanceShift.end_day_offset, AttendanceShift.shift_kind).join(AttendanceShift,
        AttendanceShift.id == ShiftSchedule.shift_id).where(ShiftSchedule.employee_id == emp.id,
        ShiftSchedule.work_date.between(start, end)).order_by(ShiftSchedule.work_date))).mappings().all()

    return {
        "schedule": [dict(item) for item in schedule],
        "locked_periods": locked_periods,
        "pending_recalculation_days": len(pending),
        "period": period,
        "summary": {
            "worked_days": worked_days,
            "absent_days": absent_days,
            "missing_punch_days": missing,
            "late_minutes": late_minutes,
            "early_leave_minutes": early_minutes,
            **measured_totals(days),
            "ot_hours": round(ot_minutes / 60, 1),
        },
        "days": [{
            "overtime_compensation": compensation_views.get(r.id),
            "needs_recalculation": bool(pending.get((r.employee_id,r.work_date))),
            "work_date": r.work_date.isoformat(),
            "standard_minutes": r.standard_minutes,
            "actual_minutes": r.actual_minutes,
            **punctuality,
            "outing_minutes": r.outing_minutes,
            "trip_minutes": r.trip_minutes,
            "trip_message": "单列记录，尚未并入出勤与工资" if r.trip_minutes is not None else None,
            "outing_message": "单列记录，尚未并入出勤与工资" if r.outing_minutes is not None else None,
            "ot_minutes": (r.workday_ot_minutes or 0)
            + (r.restday_ot_minutes or 0)
            + (r.holiday_ot_minutes or 0),
            "late_minutes": r.late_minutes,
            "early_leave_minutes": r.early_leave_minutes,
            "is_absent": r.is_absent,
            "is_missing_punch": r.is_missing_punch,
            "exceptions": r.exceptions,
        } for r, punctuality in zip(rows, days)],
    }


# ---------- 我的申请（审批流） ----------

@router.get('/makeup-time-options')
async def my_makeup_time_options(db: DbSession, principal: CurrentPrincipal, work_date: date,
                                 actual_date: date, time: str = Query(min_length=5, max_length=5)) -> dict:
    from app.services.group_timezone_history import timezone_record_for_schedule
    from app.services.makeup_time import candidates
    from app.services.request_contract import minute

    employee = await _require_employee(db, principal)
    try:
        if (actual_date - work_date).days not in (0, 1):
            raise ValueError('实际日期须为排班当天或次日，请核对日期。')
        clock = minute(time)
        history = await timezone_record_for_schedule(db, employee.id, work_date)
        if history is None:
            return {'timezone': None, 'status': 'legacy', 'options': []}
        options = candidates(history, actual_date, clock)
    except ValueError as error:
        raise ApiError('MAKEUP_TIME_INVALID', str(error), 422) from None
    status = {0: 'nonexistent', 1: 'unique', 2: 'repeated'}[len(options)]
    return {'timezone': history.timezone, 'status': status,
            'options': [{'value': label, 'local_time': instant.isoformat(timespec='minutes')}
                        for label, instant in zip(('first', 'second'), options)] if status == 'repeated' else []}


@router.get("/makeup-hints")
async def my_makeup_hints(db: DbSession, principal: CurrentPrincipal) -> dict:
    employee = await _require_employee(db, principal)
    from app.services.makeup_completion import SHANGHAI, current_employee_period, rule_for
    from app.services.attendance_freshness import events, row_status
    from app.services.attendance_inputs import signatures

    hidden = {"visible": False, "days": []}
    today = datetime.now(SHANGHAI).date()
    try:
        rule = await rule_for(db, employee)
        if rule.allow_makeup and rule.allow_both_punches and rule.belong_mode == 'schedule_day':
            hidden["allow_both"] = True
        if rule.allow_makeup and rule.allow_punch_correction and rule.belong_mode == 'schedule_day':
            hidden["allow_correction"] = True
        if not rule.allow_makeup or rule.hint_mode == "none":
            return hidden
        if rule.hint_mode == "recent_days" and 1 <= (rule.hint_recent_days or 0) <= 92:
            start = today - timedelta(days=rule.hint_recent_days)
        elif rule.hint_mode == "whole_month":
            _, start, _ = await current_employee_period(db, employee, today)
        else:
            return hidden
    except (ValueError, TypeError):
        return hidden

    rows = (await db.execute(select(DailyAttendance).where(
        DailyAttendance.employee_id == employee.id,
        DailyAttendance.work_date.between(start, today),
    ).order_by(DailyAttendance.work_date.desc()))).scalars().all()
    days = []
    pending = False
    if rows:
        changes = await events(db, [employee.id], start, today)
        inputs, _, assignments, outings, trips = await signatures(db, [employee.id], start, today, with_assignments=True,with_outing=True,with_trip=True)
        from app.services.attendance_punctuality import display_punctuality
        from app.services.exempt_attendance_result import payload as effective_attendance
        for row in rows:
            if row_status(row, changes, inputs, assignments, outings, trips):
                pending = True
                continue
            value = effective_attendance(row)
            punctuality = display_punctuality(row, value)
            attendance = value or {'is_missing_punch': row.is_missing_punch,
                                   'late_minutes': row.late_minutes, 'early_leave_minutes': row.early_leave_minutes}
            if attendance['is_missing_punch'] or punctuality['late_abnormal'] or punctuality['early_leave_abnormal']:
                late = punctuality['actual_late_minutes']
                early = punctuality['actual_early_leave_minutes']
                days.append({"work_date": row.work_date.isoformat(),
                             "missing_punch": attendance['is_missing_punch'],
                             "late_minutes": (late if late is not None else attendance['late_minutes'])
                             if punctuality['late_abnormal'] else 0,
                             "early_leave_minutes": (early if early is not None else attendance['early_leave_minutes'])
                             if punctuality['early_leave_abnormal'] else 0})
    return {**hidden, "visible": True, "start": start.isoformat(), "end": today.isoformat(),
            "pending": pending, "days": days}


class LeaveRequest(BaseModel):
    # W13 反馈⑧：扩展出差/外出/调休申请类型
    # W14 反馈⑤：补卡业务类型从 punch_correction 统一为 makeup（与审批流 BUSINESS_TYPES 对齐）；
    # punch_correction 保留兼容（提交时映射到 makeup）
    request_type: str = Field(
        pattern="^(leave|overtime|punch_correction|makeup|business_trip|outing|compensatory|regular|transfer|resign|contract|salary_adjust|si_change|training)$"
    )
    title: str = Field(min_length=1, max_length=128)
    detail: dict = Field(default_factory=dict, description="业务表单内容保存时的内容")
    request_id: str | None = Field(default=None, max_length=64)


# 员工端类型 → 审批流业务类型（W14 反馈⑤：覆盖所有表单类型）
REQUEST_TYPE_TO_BUSINESS = {
    "leave": "leave",
    "overtime": "overtime",
    "punch_correction": "makeup",
    "makeup": "makeup",
    "business_trip": "business_trip",
    "outing": "outing",
    "compensatory": "compensatory",
    "regular": "regular",
    "transfer": "transfer",
    "resign": "resign",
    "contract": "contract",
    "salary_adjust": "salary_adjust",
    "si_change": "si_change",
    "training": "training",
}


@router.get('/comp-leave-types')
async def my_comp_leave_types(db: DbSession, principal: CurrentPrincipal, on_date: date | None = None):
    from zoneinfo import ZoneInfo
    from app.services.personal_leave_types import personal_comp_balance
    employee = await _require_employee(db, principal)
    day = on_date or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    from app.services.comp_credit import active_type
    try:
        kind = await active_type(db)
    except ValueError as exc:
        raise ApiError('COMP_LEAVE_TYPE_CONFLICT', str(exc), status=409) from None
    from app.services.leave_usage import eligible_by_gender, profile_gender, supports_personal_application
    if kind is not None and kind.gender_limit != 'none':
        if not eligible_by_gender(kind, await profile_gender(db, employee.id)):
            return {'on_date': day, 'items': []}
    if kind is None or not supports_personal_application(kind):
        return {'on_date': day, 'items': []}
    from app.services.leave_usage import LeaveUsageError
    try:
        balance = await personal_comp_balance(db, employee.id, kind, day)
    except LeaveUsageError as exc:
        raise ApiError('COMP_LEAVE_BALANCE_REVIEW', str(exc), status=409) from None
    return {'on_date': day, 'items': [dict(id=kind.id, key=kind.key, name=kind.name, **({'require_proof': True} if kind.require_proof else {}), **balance)]}


@router.get('/leave-types')
async def my_leave_types(db: DbSession, principal: CurrentPrincipal, on_date: date | None = None):
    from zoneinfo import ZoneInfo
    from app.services.personal_leave_types import catalog
    employee = await _require_employee(db, principal)
    return await catalog(db, employee.id, on_date or datetime.now(ZoneInfo('Asia/Shanghai')).date())


@router.get('/salary-adjust-basis')
async def my_salary_adjust_basis(effective_date: date, db: DbSession, principal: CurrentPrincipal):
    from app.services.salary_adjust_approval import CompletionError, employee_basis
    employee = await _require_employee(db, principal)
    try:
        return await employee_basis(db, employee.id, effective_date)
    except CompletionError as exc:
        raise ApiError('SALARY_ADJUST_INVALID', str(exc), status=409) from None


@router.get('/personnel-options')
async def personnel_options(db: DbSession, principal: CurrentPrincipal,
                            department_id: int | None = Query(default=None, ge=1, le=2147483647)):
    emp = await _require_employee(db, principal)
    if emp.status not in ('active', 'probation'):
        raise NotFound('当前员工状态不能提交转正或调动申请')
    from app.models.system import Department, Position
    departments = (await db.scalars(select(Department).where(Department.status == 'active')
        .order_by(Department.sort_no, Department.id))).all()
    positions = []
    if department_id is not None:
        if department_id not in {row.id for row in departments}:
            raise NotFound('目标部门已停用或不存在，请重新选择')
        positions = (await db.scalars(select(Position).where(Position.status == 'active',
            (Position.department_id == department_id) | Position.department_id.is_(None))
            .order_by(Position.id))).all()
    return {'departments': [{'id': row.id, 'name': row.name} for row in departments],
            'positions': [{'id': row.id, 'name': row.name, 'department_id': row.department_id} for row in positions]}


@router.post("/requests", status_code=201)
async def create_request(
    payload: LeaveRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """发起申请：走审批模板（该 business_type 的已发布模板）。

    同一申请标识重试不重复创建；不同内容、不同申请使用独立来源标识。
    """
    emp = await _require_employee(db, principal)

    # W14 反馈⑤：员工端类型 → 审批流业务类型（punch_correction → makeup 等）
    business_type = REQUEST_TYPE_TO_BUSINESS.get(payload.request_type, payload.request_type)
    if business_type == 'compensatory':
        from app.services.comp_credit import LEGACY_APPLICATION
        raise ApiError('COMP_LEAVE_USE_TIMED_APPLICATION', LEGACY_APPLICATION, status=409)
    if business_type == 'si_change':
        raise Forbidden('insurance:write', '如需调整社保或公积金，请联系负责社保的 HR。')

    tpl = (await db.execute(
        select(FlowTemplate).where(
            FlowTemplate.business_type == business_type,
            FlowTemplate.status == "published",
        )
    )).scalar_one_or_none()
    if tpl is None or tpl.current_version_id is None:
        raise NotFound(
            f"「{BUSINESS_TYPE_LABELS.get(business_type, '此类申请')}」的审批流程尚未发布。"
            "请联系管理员，在流程模板中发布后再提交。"
        )

    today = date.today().isoformat()
    title = payload.title.strip()
    if not title:
        raise ApiError("REQUEST_INVALID", "请填写申请标题", status=422)
    try:
        detail = normalize_detail(business_type, payload.detail)
        digest = payload_hash(business_type, title, detail, emp.id)
        idempotency_key, client_id = retry_key(principal.user_id, payload.request_id, digest, today)
    except ValueError as exc:
        raise ApiError("REQUEST_INVALID", str(exc), status=422)
    if business_type == 'overtime':
        from app.services.attendance_freshness import lock_sources
        await lock_sources(db)
    from sqlalchemy import text as _text
    await db.execute(_text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key(idempotency_key)})
    exists = (await db.execute(select(FlowInstance).where(
        FlowInstance.idempotency_key == idempotency_key).execution_options(populate_existing=True))).scalar_one_or_none()
    if exists is not None:
        if (exists.form_snapshot or {}).get('_request', {}).get('payload_hash') != digest:
            raise ApiError("REQUEST_CONFLICT", "同一申请标识的内容已改变，请关闭表单后重新发起新的申请", status=409)
        await _commit_request_write(request, db, principal)
        return {"instance_id": exists.id, "status": exists.status,
                "message": "该申请已提交，本次未重复创建。", "idempotent": True}
    if business_type == 'business_trip' and detail.get('time_mode') != 'specified':
        raise ApiError('REQUEST_INVALID', '新出差申请请填写申报起止日期和时间', status=422)
    cap_proof=await _check_overtime_cap(db,emp,detail) if business_type=='overtime' else None
    source_id = str(uuid4())
    form = dict(detail)
    form.update(applicant_employee_id=emp.id, applicant_name=emp.name,
                request_type=business_type, title=title)
    form['_request'] = {'version': 1, 'source_id': source_id, 'client_request_id': client_id,
                        'owner_employee_id': emp.id, 'payload_hash': digest}

    if cap_proof is not None:form['_overtime_cap_submit']=cap_proof
    inst = FlowInstance(
        business_type=business_type,
        business_id=f"myreq-{source_id}",
        template_version_id=tpl.current_version_id,
        applicant_id=principal.user_id,
        status="pending",
        current_node_key="start",
        form_snapshot=form,
        idempotency_key=idempotency_key,
    )
    db.add(inst)
    await db.flush()

    if business_type == 'training':
        from app.services.training_reservations import reserve
        await reserve(db, inst)
    await apply_leave_usage(db, 'reserve', inst)
    await _capture_makeup_target(db, inst)
    await _capture_contract(db, inst)
    await _capture_salary_adjust(db, inst)
    if inst.business_type in ('regular', 'transfer', 'resign'):
        from app.services.personnel_approval_effects import capture
        from app.services.approval_completion import CompletionError
        try:
            await capture(db, inst)
        except (CompletionError, ValueError) as exc:
            raise ApiError('PERSONNEL_REQUEST_INVALID', str(exc), status=409) from None
    form = dict(inst.form_snapshot)
    if business_type == 'leave':
        metadata = dict(form['_request'])
        business = {k: v for k, v in form.items() if k not in RESERVED and not k.startswith('_')}
        metadata['last_payload_hash'] = payload_hash(business_type, title, business, emp.id)
        form['_request'] = metadata
        inst.form_snapshot = form
    # W16：统一路由引擎——从模板头推进（条件穿透/并行分支/抄送/自动通过/
    # 审批人为空处理全部在 approval_runtime.advance 内）
    from sqlalchemy import text as _text

    from app.services import approval_runtime

    ver_def = (await db.execute(
        _text("SELECT definition FROM flow_template_version WHERE id = :i"),
        {"i": tpl.current_version_id},
    )).scalar_one()
    nodes = (ver_def or {}).get("nodes") or []
    variables = dict(form)
    variables["_definition"] = ver_def or {}
    result = await approval_runtime.advance(
        db, inst, nodes, None, variables, action_count=0,
    )
    for lg in result.logs:
        db.add(FlowActionLog(
            instance_id=inst.id, node_instance_id=None,
            node_key=lg.get("node_key"),
            action=lg["action"], actor_id=lg.get("actor_id", principal.user_id),
            comment=lg.get("comment"), form_snapshot={},
            created_at=datetime.now(timezone.utc),
        ))
    await _finish_advance(db, inst, result)
    if result.finished:
        if inst.status == "terminated":
            raise NotFound(
                "流程无法开始：「"
                + (result.logs[-1]["comment"] if result.logs else "审批人为空")
                + "」。请联系管理员修正审批模板。"
            )
    await _commit_request_write(request, db, principal)
    return {
        "instance_id": inst.id, "status": inst.status,
        "message": ("培训申请已提交，名额已预留；批准后正式报名。" if inst.business_type == "training"
                    else "申请已提交，等待审批。") if inst.status == "pending"
        else ("申请已自动通过并生成请假记录；考勤需重新计算。" if inst.business_type == "leave"
              else "申请已自动通过并补入打卡；考勤需重新计算。" if inst.business_type == "makeup"
              else "合同申请已通过，已登记合同办理结果。" if inst.business_type == "contract"
            else "培训申请已通过，已正式报名。" if inst.business_type == "training"
              else "申请已提交（流程自动通过）。"),
        "idempotent": False,
    }


async def _own_requests(db, principal, employee_id):
    # 从排班页替他人提交的申请涉及其他员工，只在提交人仍有维护权限并负责该员工时开放。
    from app.models.schedule_change import ScheduleChangeRequest
    from app.services.employee_access import employee_access
    from app.services.secondment import attendance_date_scope
    self_schedule = select(ScheduleChangeRequest.instance_id).where(ScheduleChangeRequest.employee_id == employee_id)
    schedule_visible = or_(FlowInstance.business_type != 'schedule_change', and_(FlowInstance.id.in_(self_schedule),
        FlowInstance.form_snapshot['_secondment_schedule']['own_request'].as_boolean().is_(True)))
    if principal.has_permission('attendance:write'):
        access = await employee_access(db, principal)
        schedule_visible = or_(schedule_visible, FlowInstance.id.in_(
            select(ScheduleChangeRequest.instance_id).where(attendance_date_scope(
                access, ScheduleChangeRequest.employee_id, ScheduleChangeRequest.work_date))))
    owner = FlowInstance.form_snapshot['applicant_employee_id'].as_string()
    return (FlowInstance.applicant_id == principal.user_id) & schedule_visible & or_(
        FlowInstance.business_type.not_in(('regular', 'transfer', 'resign', 'si_change')),
        owner.is_(None), owner == str(employee_id),
    )


def _request_list_query(*columns):
    return select(
        FlowInstance.id, FlowInstance.business_type, FlowInstance.status,
        FlowInstance.form_snapshot, FlowInstance.created_at, *columns,
    )


@router.get("/requests", response_model=list[dict])
async def my_requests(
    request: Request, db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    employee_id = await _request_list_employee_id(db, request, principal)
    rows = (await db.execute(
        _request_list_query().where(await _own_requests(db, principal, employee_id))
        .order_by(FlowInstance.id.desc()).limit(50)
    )).all()
    return await _request_items(db, employee_id, rows)


@router.get('/requests/page', response_model=dict)
async def my_requests_page(
    request: Request, db: DbSession, principal: CurrentPrincipal,
    page: int = Query(default=1, ge=1, le=2147483647),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict:
    employee_id = await _request_list_employee_id(db, request, principal)
    own = await _own_requests(db, principal, employee_id)
    records = (await db.execute(_request_list_query(func.count().over().label('total')).where(own)
        .order_by(FlowInstance.id.desc()).offset((page-1)*page_size).limit(page_size))).all()
    if records:
        total = records[0].total
    elif page == 1:
        total = 0
    else:
        # 页码超过有记录的最后一页，窗口结果为空但仍需保留总数。
        total = await db.scalar(select(func.count()).select_from(FlowInstance).where(own))
    return dict(total=total, page=page, page_size=page_size,
                items=await _request_items(db, employee_id, records))


async def _request_items(db, employee_id, rows):
    makeup_cards = {}
    for r in rows:
        if r.business_type == 'makeup':
            result = (r.form_snapshot or {}).get('_makeup_result')
            if isinstance(result, dict) and type(result.get('punch_id')) is int:
                makeup_cards[r.id] = result['punch_id']
    revoked = set()
    if makeup_cards:
        revoked = set((await db.execute(select(PunchRecord.id).where(
            PunchRecord.id.in_(makeup_cards.values()), PunchRecord.employee_id == employee_id,
            PunchRecord.source_system == 'makeup_approval',
            PunchRecord.makeup_revocation.is_not(None)))).scalars())
    return [{
        **resubmission_options(r), "instance_id": r.id, "business_type": r.business_type,
        "title": (r.form_snapshot or {}).get("title", ""),
        "leave_days": (r.form_snapshot or {}).get('days') if r.business_type == 'leave' and (r.form_snapshot or {}).get('_leave_charge') else None,
        **({"makeup_applied": bool((r.form_snapshot or {}).get('_makeup_result'))} if r.business_type == 'makeup' else {}),
        **({"makeup_revoked": makeup_cards.get(r.id) in revoked} if r.business_type == 'makeup' else {}),
        "status": r.status, "submitted_at": r.created_at.isoformat()
        if r.created_at else None,
    } for r in rows]


@router.get("/requests/{instance_id}", response_model=dict)
async def my_request_detail(
    instance_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    emp = await _require_employee(db, principal)
    inst = await db.scalar(select(FlowInstance).where(FlowInstance.id == instance_id, await _own_requests(db, principal, emp.id)))
    # 只能看自己的申请（INV-041：他人的 404）
    if inst is None or inst.applicant_id != principal.user_id:
        raise NotFound("申请不存在")

    logs = (await db.execute(
        select(FlowActionLog).where(FlowActionLog.instance_id == instance_id)
        .order_by(FlowActionLog.id)
    )).scalars().all()
    nodes = (await db.execute(
        select(FlowNodeInstance).where(FlowNodeInstance.instance_id == instance_id)
        .order_by(FlowNodeInstance.id)
    )).scalars().all()
    salary_adjust_effect = None
    if inst.business_type == 'salary_adjust':
        from app.services.salary_adjust_approval import SalaryAdjustApprovalEffect, effect_view as salary_effect_view
        row = await db.get(SalaryAdjustApprovalEffect, inst.id)
        if row is not None and row.employee_id == emp.id:
            salary_adjust_effect = salary_effect_view(row)
    contract_effect = None
    contract_form = None
    if inst.business_type == 'contract':
        from app.services.contract_approval import ContractApprovalEffect, effect_view, public_form
        contract_form = public_form(inst.id, inst.form_snapshot)
        effect = await db.get(ContractApprovalEffect, inst.id)
        if effect is not None and effect.employee_id == emp.id:
            contract_effect = effect_view(effect)
    personnel_effect = None
    training_form = None
    if inst.business_type == 'training':
        from app.services.training_request_names import own_form
        training_form = own_form(inst.id, inst.form_snapshot)
    if inst.business_type in ('regular', 'transfer', 'resign'):
        from app.models.personnel_effect import PersonnelApprovalEffect
        effect = await db.scalar(select(PersonnelApprovalEffect).where(PersonnelApprovalEffect.instance_id == inst.id))
        if effect is not None:
            personnel_effect = {
                'id': effect.id, 'status': effect.status, 'effective_date': effect.effective_date.isoformat(),
                'last_work_date': effect.source_snapshot.get('last_work_date'),
                'last_pay_date': effect.source_snapshot.get('last_pay_date'),
                'message': effect.message, 'applied_at': effect.applied_at.isoformat() if effect.applied_at else None,
                'target_department_id': effect.target_department_id, 'target_position_id': effect.target_position_id,
            }
    form = inst.form_snapshot
    if inst.business_type in ('regular', 'transfer', 'resign', 'salary_adjust'):
        form = {k: v for k, v in (form or {}).items() if not k.startswith('_')}
    elif inst.business_type == 'contract':
        form = contract_form
    elif inst.business_type == 'training':
        form = training_form
    leave_view = {}
    if inst.business_type == 'leave':
        from app.models.attendance import LeaveType
        from app.services.leave_proofs import visible_proof
        form = {k: v for k, v in (form or {}).items() if k != 'proof_id'}
        leave_view['proof'] = await visible_proof(db, principal, instance_id=inst.id)
        leave_view['require_proof'] = bool(await db.scalar(select(LeaveType.require_proof).where(
            LeaveType.key == (inst.form_snapshot or {}).get('leave_type'))))
    return {
        **leave_view, **resubmission_options(inst), "instance_id": inst.id, "business_type": inst.business_type,
        **({'salary_adjust_effect': salary_adjust_effect} if inst.business_type == 'salary_adjust' else {}),
        **({'contract_effect': contract_effect} if inst.business_type == 'contract' else {}),
        **({'personnel_effect': personnel_effect} if inst.business_type in ('regular', 'transfer', 'resign') else {}),
        "status": inst.status,
        "reject_strategy": inst.reject_strategy,
        "action_count": inst.action_count,
        "form": form,
        "nodes": [{
            "node_key": n.node_key, "name": n.name,
            "status": n.status,
        } for n in nodes],
        "timeline": [{
            "action": lg.action, "actor_id": lg.actor_id,
            "comment": (lg.form_snapshot or {}).get('note') if lg.action == 'step_note' else lg.comment,
            "at": lg.created_at.isoformat()
            if lg.created_at else None,
        } for lg in logs],
    }


# ---------- 待我审批 ----------

@router.get("/todo", response_model=list[dict])
async def my_todo(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    """待我审批的节点（员工端首页待办卡片 + HR 审批共用）。

    注意：**不要求关联员工**——管理员账号（employee_id=None）
    也可能是指定的审批人，按 user_id 匹配即可。但必须有
    portal:access 权限（审批人是被授予该权限的角色成员）。
    """
    if not principal.has_permission("portal:access"):
        raise Forbidden(
            "portal:access",
            "当前账号没有待办审批权限，请联系管理员调整角色设置。",
        )
    rows = (await db.execute(
        select(FlowNodeInstance, FlowInstance)
        .join(FlowInstance, FlowInstance.id == FlowNodeInstance.instance_id)
        .where(
            FlowNodeInstance.assignee_id == principal.user_id,
            FlowNodeInstance.status == "pending",
            FlowInstance.status == "pending",
        )
        .order_by(FlowNodeInstance.id.desc())
    )).all()
    # 同节点待办总数（会签时前端可显示「3 人会签」）
    inst_ids = {i.id for _, i in rows}
    group_counts: dict[tuple[int, str], int] = {}
    if inst_ids:
        g_rows = (await db.execute(
            select(FlowNodeInstance.instance_id, FlowNodeInstance.node_key,
                   func.count(FlowNodeInstance.id))
            .where(FlowNodeInstance.instance_id.in_(inst_ids),
                   FlowNodeInstance.status == "pending")
            .group_by(FlowNodeInstance.instance_id, FlowNodeInstance.node_key)
        )).all()
        group_counts = {(r[0], r[1]): r[2] for r in g_rows}
    from app.services.approval_field_updates import attach_notes, current_notes
    from app.services.approval_step_fields import frozen_step, project_step_row
    from app.services.leave_proofs import step_proof_fields, step_proofs
    proofs = await step_proofs(db, principal, [i for _, i in rows])
    versions = {i.template_version_id for _, i in rows}
    definitions = dict((await db.execute(select(FlowTemplateVersion.id, FlowTemplateVersion.definition)
        .where(FlowTemplateVersion.id.in_(versions)))).all()) if versions else {}
    result = []
    notes = await current_notes(db, inst_ids)
    for n, i in rows:
        step = frozen_step(definitions.get(i.template_version_id), n.node_key)
        row = approval_row_view({
            "node_id": n.id, "instance_id": i.id,
            "business_type": i.business_type,
            "node_name": n.name,
            "node_type": n.node_type,
            "reject_strategy": step.get("reject_strategy", i.reject_strategy),
            "can_reject_to_applicant": allows_applicant_correction(i),
            "applicant_id": i.applicant_id,
            "applicant_name": None,
            "group_pending": group_counts.get((i.id, n.node_key), 1),
            "need_all_or": n.need_all_or,
            "form": i.form_snapshot,
            "submitted_at": i.created_at.isoformat() if i.created_at else None,
        }, principal, assigned=True)
        row = project_step_row(row, step, principal)
        row.update(step_proof_fields(row, principal, i.id, proofs))
        result.append(attach_notes(row, notes.get(i.id, []), principal, step))
    from app.services.leave_labels import attach_approval_leave_labels
    await attach_approval_leave_labels(db, result)
    return result


def allows_applicant_correction(inst):
    if inst.business_type == 'salary_adjust':
        from app.services.salary_adjust_approval import verified_proof
        return bool(verified_proof(inst.id, inst.form_snapshot))
    if inst.business_type == 'contract':
        from app.services.contract_approval import verified_proof
        return bool(verified_proof(inst.id, inst.form_snapshot))
    return inst.business_type in SCHEMAS and inst.business_type != 'compensatory'


def resubmission_options(inst):
    if inst.status != 'rejected':
        return {'can_resubmit':False}
    if allows_applicant_correction(inst):
        return {'can_resubmit':True}
    reasons = {
        'contract':'这份旧申请没有可核对的原合同条款。如需办理，请发起新的合同申请。',
        'salary_adjust':'这份旧申请没有可核对的原工资标准。如需调薪，请发起新的调薪申请。',
    }
    reason = reasons.get(inst.business_type)
    return {'can_resubmit':False, **({'resubmit_message':reason} if reason else {})}


class ApproveAction(BaseModel):
    model_config = ConfigDict(extra='forbid')

    action: str = Field(pattern="^(approve|reject|reject_to_applicant)$")
    field_updates: dict = Field(default_factory=dict)
    comment: str | None = Field(default=None, max_length=500)


@router.post("/todo/{node_id}/act", response_model=dict)
async def act_on_todo(
    node_id: int, payload: ApproveAction, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """按申请提交时的流程版本处理审批，保留每个人的决定及各轮待办。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden(
            "portal:access",
            "当前账号没有待办审批权限，请联系管理员调整角色设置。",
        )
    node = await db.get(FlowNodeInstance, node_id)
    if node is None or node.assignee_id != principal.user_id:
        raise NotFound("待办不存在")
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    inst = (await db.execute(select(FlowInstance).where(FlowInstance.id == node.instance_id)
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    await db.refresh(node)
    if inst is None or inst.status != "pending":
        raise NotFound("该申请不在待审批状态")
    if node.status != "pending" or node.assignee_id != principal.user_id:
        raise NotFound("该待办已被处理或转交")
    if inst.business_type == 'si_change':
        raise Forbidden('insurance:write', '旧参保申请只能查看。如需变更，请联系 HR 办理。')
    require_approval_contents(principal, inst.business_type, inst.form_snapshot, instance_id=inst.id)

    from app.services.approval_handling import self_restricted
    if payload.action == "approve" and self_restricted(inst, principal.user_id, principal.employee_id):
        raise NotFound("这份申请须由其他审批人批准。")
    direct_return = payload.action == 'reject_to_applicant'
    if direct_return and not allows_applicant_correction(inst):
        raise NotFound('这类旧申请不支持修改后重提，请联系审批管理员。')
    if direct_return and not (payload.comment or '').strip():
        raise ApiError('REJECTION_REASON_REQUIRED', '请填写驳回原因，方便提交人修改。', status=422)
    from app.services.approval_step_fields import apply_step_input
    await apply_step_input(db, inst, node, principal, payload.action, payload.field_updates)
    result = await process_approval_vote(db, inst, node, principal.user_id,
        'reject' if direct_return else payload.action, payload.comment, direct_return=direct_return)
    await _commit_request_write(request, db, principal)
    return result


async def process_approval_vote(db, inst, node, actor_id, action, comment, *, admin_action=None, direct_return=False):
    """申请与待办已核对并加锁。由实际入口按当时的登录与范围复核后提交。"""
    if not can_transition(inst.status, action):
        raise NotFound(
            "该申请当前不能执行这项操作，请刷新后核对申请状态"
        )

    from app.services.approval_handling import further_signature, require_distinct_vote, required_signatures
    if action == "approve":
        await require_distinct_vote(db, node, actor_id)
    if action == "approve" and further_signature(db, node, actor_id, comment):
        return {"instance_id": inst.id, "status": "pending", "message": "已同意，等待下一位审批人。"}
    now = datetime.now(timezone.utc)
    node.status = "approved" if action == "approve" else "rejected"
    if action == "approve":
        node.approved_count += 1
    else:
        node.rejected_count += 1

    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=node.id,
        node_key=node.node_key,
        action=action, actor_id=actor_id,
        comment=comment,
        form_snapshot={"status_after": inst.status, **({"admin_action": admin_action} if admin_action else {})},
        created_at=now,
    ))

    from sqlalchemy import text as _text

    from app.services import approval_runtime

    ver_def = (await db.execute(
        _text("SELECT definition FROM flow_template_version WHERE id = :i"),
        {"i": inst.template_version_id},
    )).scalar_one_or_none()
    nodes = ((ver_def or {}).get("nodes")) or []
    variables = dict(inst.form_snapshot or {})
    variables["_definition"] = ver_def or {}

    from app.services import approval_canvas_runtime as canvas, approval_rework

    is_canvas = canvas.is_canvas_definition(ver_def or {})
    await db.flush()
    group = await approval_rework.approval_group(db, inst, node)
    decision = approval_runtime.group_decision(
        [n.status for n in group], node.need_all_or, node.min_approvals, canvas=is_canvas,
    )
    if not is_canvas and node.status == "rejected":
        # 旧单沿用提交当时的规则，一人驳回即交还发起人。
        decision = "rejected"
    decision = required_signatures(group, decision)
    if direct_return or admin_action in ("reject", "return"):
        decision = "rejected"
    inst.action_count += 1
    if decision is None:
        # 组未完成：等待其他人
        return {
            "instance_id": inst.id, "status": inst.status,
            "message": "已记录你的审批（等待其他审批人）。",
        }
    if decision == "rejected":
        if (is_canvas or direct_return or admin_action in ("return", "reject")) and await approval_rework.return_to_previous(
            db, inst, node, group, ver_def, actor_id,
            force_previous=admin_action == "return", force_applicant=direct_return or admin_action == "reject",
        ):
            return {"instance_id": inst.id, "status": inst.status, "message": "已退回上一步，等待重新审批。"}
        inst.status = "rejected"
        inst.finished_at = now
        await apply_leave_usage(db, 'release_instance', inst)
        if inst.business_type == 'training':
            from app.services.training_reservations import release
            await release(db, inst)
        return {
            "instance_id": inst.id, "status": inst.status,
            "message": "已退回发起人，可修改后重新提交。" if is_canvas else "已驳回。",
        }

    # 组通过：同步组内其余 pending 待办状态，推进流程
    for n in group:
        if n.status == "pending":
            n.status = "skipped"
    if inst.canvas_progress and await approval_rework.resume_returned_steps(db, inst, group, actor_id):
        return {"instance_id": inst.id, "status": inst.status, "message": "已记录重审结果，申请继续审批。"}
    result = await approval_runtime.advance(
        db, inst, nodes, node.node_key, variables,
        action_count=inst.action_count,
    )
    for lg in result.logs:
        db.add(FlowActionLog(
            instance_id=inst.id, node_instance_id=None,
            node_key=lg.get("node_key"),
            action=lg["action"], actor_id=lg.get("actor_id", actor_id),
            comment=lg.get("comment"), form_snapshot={},
            created_at=now,
        ))
    if inst.business_type == 'salary_adjust':
        await _finish_advance(db, inst, result, salary_approver_id=actor_id)
        notice = None
    else:
        notice = await _finish_advance(db, inst, result)
    msg = "已通过。"
    if result.empty_action_used == "auto_skip":
        msg = "已通过（部分节点审批人为空已自动跳过）。"
    elif result.finished and inst.status == "approved":
        msg = "已通过，流程结束。"
    if inst.status == "approved" and inst.business_type == "leave":
        msg = "已通过并生成请假记录；考勤需重新计算。"
    elif inst.status == "approved" and inst.business_type == "makeup":
        msg = "已通过并补入打卡；考勤需重新计算。"
    elif inst.status == "approved" and inst.business_type == "salary_adjust":
        msg = "调薪已批准，工资按填写的生效日期采用新金额。"
    elif inst.status == "approved" and inst.business_type == "schedule_change":
        msg = "调班已批准，员工可以查看新班次。" + (notice or "")
    elif inst.status == "approved" and inst.business_type == "contract":
        msg = "合同申请已通过，已登记合同办理结果。"
    elif inst.status == "approved" and inst.business_type == "training":
        msg = "培训申请已通过，已正式报名。"
    elif inst.status == "terminated" and inst.business_type == "training":
        msg = "培训审批已终止，预留名额不再保留。"
    return {
        "instance_id": inst.id, "status": inst.status,
        "message": msg,
    }


class WithdrawBody(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


@router.post("/requests/{instance_id}/withdraw", response_model=dict)
async def withdraw_request(
    instance_id: int, payload: WithdrawBody, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """撤回申请（明道云：允许发起人撤回）。

    仅当流程尚无任何审批动作（action_count==0）时可撤回；撤回后可重新发起。
    """
    emp = await _require_employee(db, principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    inst = (await db.execute(select(FlowInstance).where(FlowInstance.id == instance_id, await _own_requests(db, principal, emp.id))
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if inst is None or inst.applicant_id != principal.user_id:
        raise NotFound("申请不存在")
    if inst.business_type == 'si_change':
        raise Forbidden('insurance:write', '旧参保申请只能查看。如需变更，请联系 HR 办理。')
    if inst.status != "pending":
        raise NotFound("该申请不在待审批状态，无法撤回")
    if inst.action_count > 0:
        raise NotFound("已有审批人处理过该申请，不能撤回（请联系管理员终止）")
    now = datetime.now(timezone.utc)
    inst.status = "withdrawn"
    inst.finished_at = now
    await apply_leave_usage(db, 'release_instance', inst)
    if inst.business_type == 'training':
        from app.services.training_reservations import release
        await release(db, inst)
    # 撤回所有 pending 待办
    pend = (await db.execute(
        select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == inst.id,
            FlowNodeInstance.status == "pending",
        )
    )).scalars().all()
    for n in pend:
        n.status = "cancelled"
    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=None, node_key=None,
        action="withdraw", actor_id=principal.user_id,
        comment=payload.comment, form_snapshot={},
        created_at=now,
    ))
    await _commit_request_write(request, db, principal)
    return {"instance_id": inst.id, "status": inst.status, "message": "申请已撤回。"}


class UrgeBody(BaseModel):
    comment: str | None = Field(default=None, max_length=200)


@router.post("/requests/{instance_id}/urge", response_model=dict)
async def urge_request(
    instance_id: int, payload: UrgeBody, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """催办（明道云：允许发起人催办）——向当前待办审批人追加一条提醒日志。

    提醒在前端待办列表以「催办」标记展示（FlowActionLog.action=urge）。
    频控：同一实例 1 小时内只允许 1 次。
    """
    emp = await _require_employee(db, principal)
    inst = await db.scalar(select(FlowInstance).where(FlowInstance.id == instance_id, await _own_requests(db, principal, emp.id)))
    if inst is None or inst.applicant_id != principal.user_id:
        raise NotFound("申请不存在")
    if inst.business_type == 'si_change':
        raise Forbidden('insurance:write', '旧参保申请只能查看。如需变更，请联系 HR 办理。')
    if inst.status != "pending":
        raise NotFound("该申请已结束，无需催办")
    last = (await db.execute(
        select(FlowActionLog).where(
            FlowActionLog.instance_id == inst.id,
            FlowActionLog.action == "urge",
        ).order_by(FlowActionLog.id.desc()).limit(1)
    )).scalar_one_or_none()
    if last is not None and last.created_at is not None:
        from datetime import timedelta
        if datetime.now(timezone.utc) - last.created_at < timedelta(hours=1):
            raise NotFound("1 小时内已催办过，请稍后再试")
    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=None,
        node_key=inst.current_node_key,
        action="urge", actor_id=principal.user_id,
        comment=payload.comment or "发起人催办",
        form_snapshot={}, created_at=datetime.now(timezone.utc),
    ))
    await _commit_request_write(request, db, principal)
    return {"instance_id": inst.id, "message": "已提醒审批人尽快处理。"}


class ResubmitBody(BaseModel):
    detail: dict = Field(default_factory=dict)


@router.post("/requests/{instance_id}/resubmit", response_model=dict)
async def resubmit_request(
    instance_id: int, payload: ResubmitBody, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """被驳回后重新提交（明道云：退回后再次提交）。

    规则（按实例 reject_strategy）：
    - to_applicant：从流程头重新推进（重新执行流程），表单可更新
    - to_previous：退回的审批节点重新激活（直接返回审批节点）
    """
    emp = await _require_employee(db, principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    inst = (await db.execute(select(FlowInstance).where(FlowInstance.id == instance_id, await _own_requests(db, principal, emp.id))
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if inst is None or inst.applicant_id != principal.user_id:
        raise NotFound("申请不存在")
    if inst.business_type == 'compensatory':
        from app.services.comp_credit import LEGACY_APPLICATION
        raise ApiError('COMP_LEAVE_USE_TIMED_APPLICATION', LEGACY_APPLICATION, status=409)
    if inst.business_type == 'si_change':
        raise Forbidden('insurance:write', '旧参保申请只能查看。如需变更，请联系 HR 办理。')
    if inst.status != "rejected":
        raise NotFound("仅被驳回的申请可以重新提交")

    from sqlalchemy import text as _text

    from app.services import approval_runtime

    now = datetime.now(timezone.utc)
    ver_def = (await db.execute(
        _text("SELECT definition FROM flow_template_version WHERE id = :i"),
        {"i": inst.template_version_id},
    )).scalar_one_or_none()
    nodes = ((ver_def or {}).get("nodes")) or []

    saved = dict(inst.form_snapshot or {})
    options = resubmission_options(inst)
    if not options['can_resubmit']:
        code = {'salary_adjust':'SALARY_ADJUST_INVALID', 'contract':'CONTRACT_REQUEST_INVALID'}.get(
            inst.business_type, 'REQUEST_INVALID')
        raise ApiError(code, options.get('resubmit_message', '这类旧申请只供查看，如需办理请另行申请。'), status=409)
    raw_metadata = saved.get('_request')
    if raw_metadata is not None and not isinstance(raw_metadata, dict):
        raise ApiError("REQUEST_OWNER_CONFLICT", "原申请处理信息异常，请联系管理员核对", status=409)
    modern = inst.idempotency_key.startswith(('myreq:v1:', 'myreq:legacy:'))
    metadata = dict(raw_metadata or {}) if modern else {}
    if modern and (metadata.get('version') != 1 or inst.business_id != 'myreq-' + str(metadata.get('source_id'))):
        raise ApiError("REQUEST_OWNER_CONFLICT", "原申请来源信息异常，请联系管理员核对", status=409)
    owner_id = metadata.get('owner_employee_id', saved.get('applicant_employee_id'))
    if owner_id != emp.id or saved.get('applicant_employee_id') != emp.id:
        raise ApiError("REQUEST_OWNER_CONFLICT", "原申请员工信息不一致，请联系管理员核对后再处理", status=409)
    try:
        reject_reserved(payload.detail)
        business = {k: v for k, v in saved.items() if k not in RESERVED and not k.startswith('_')}
        if inst.business_type == 'business_trip':
            original_timed = business.get('time_mode') == 'specified'
            if not original_timed and any(k in payload.detail for k in ('time_mode', 'start_time', 'end_time')):
                raise ValueError('旧出差单保持仅日期模式；如需申报时刻，请另发新申请')
            if original_timed and payload.detail.get('time_mode', 'specified') != 'specified':
                raise ValueError('出差重提须保留完整申报时刻')
        if inst.business_type == 'contract' and payload.detail.get('contract_action', business['contract_action']) != business['contract_action']:
            business = {}
        business.update(payload.detail)
        normalized = normalize_detail(inst.business_type, business)
    except ValueError as exc:
        raise ApiError("REQUEST_INVALID", str(exc), status=422)
    cap_proof=await _check_overtime_cap(db,emp,normalized,instance_id=inst.id,old_form=inst) if inst.business_type=='overtime' else None
    title = saved.get('title') or '历史申请（原记录未保存标题）'
    metadata.setdefault('version', 1)
    metadata.setdefault('source_id', str(uuid5(NAMESPACE_URL, f'hrms:legacy-request:{inst.id}')))
    metadata.setdefault('owner_employee_id', emp.id)
    metadata['last_payload_hash'] = payload_hash(inst.business_type, title, normalized, emp.id)
    normalized.update(applicant_employee_id=emp.id, applicant_name=emp.name,
                      request_type=inst.business_type, title=title, _request=metadata)
    if cap_proof is not None:normalized['_overtime_cap_submit']=cap_proof
    if inst.business_type == 'leave' and saved.get('proof_id') and not normalized.get('proof_id'):
        from app.services.leave_proofs import clear_instance_proof
        try:
            await clear_instance_proof(db, instance_id=inst.id, employee_id=emp.id)
        except ValueError as exc:
            raise ApiError('LEAVE_NOT_APPLIED', str(exc), status=409) from None
    inst.form_snapshot = normalized
    await apply_leave_usage(db, 'reserve', inst)
    await _capture_makeup_target(db, inst)
    await _capture_contract(db, inst)
    await _capture_salary_adjust(db, inst)
    if inst.business_type in ('regular', 'transfer', 'resign'):
        from app.services.personnel_approval_effects import capture
        from app.services.approval_completion import CompletionError
        try:
            await capture(db, inst)
        except (CompletionError, ValueError) as exc:
            raise ApiError('PERSONNEL_REQUEST_INVALID', str(exc), status=409) from None
    normalized = dict(inst.form_snapshot)
    metadata = dict(normalized['_request'])
    business = {k: v for k, v in normalized.items() if k not in RESERVED and not k.startswith('_')}
    metadata['last_payload_hash'] = payload_hash(inst.business_type, title, business, emp.id)
    normalized['_request'] = metadata
    inst.form_snapshot = normalized
    variables = dict(inst.form_snapshot or {})
    variables["_definition"] = ver_def or {}

    # 清理遗留 pending 待办（驳回时组内其他人可能仍 pending）
    stale = (await db.execute(
        select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == inst.id,
            FlowNodeInstance.status == "pending",
        )
    )).scalars().all()
    for n in stale:
        n.status = "cancelled"

    inst.action_count += 1
    inst.status = "pending"
    inst.finished_at = None

    if inst.business_type == 'training':
        from app.services.training_reservations import reserve
        await reserve(db, inst)
    restart_at_beginning = (inst.canvas_progress or {}).get("applicant_restart", False)
    if restart_at_beginning or (inst.canvas_progress or {}).get("review_routes"):
        inst.canvas_progress = None
    start_key = None  # to_applicant / 默认：从头重跑
    from app.services.approval_canvas_runtime import is_canvas_definition
    if not restart_at_beginning and not is_canvas_definition(ver_def or {}) and inst.reject_strategy == "to_previous" and inst.current_node_key:
        # 直接返回被驳回的节点：重新为该节点生成待办
        cur = next(
            (n for n in nodes if isinstance(n, dict)
             and (n.get("id") or n.get("key")) == inst.current_node_key),
            None,
        )
        if cur is not None and cur.get("type") in approval_runtime.APPROVABLE:
            rule = cur.get("approver_rule") or {}
            assignees = await approval_runtime.resolve_assignees(
                db, rule, variables.get("applicant_employee_id"))
            assignees = [a for a in assignees if a]
            if not assignees and rule.get("type") == "department_manager":
                status = approval_runtime.AdvanceResult()
                approval_runtime.queue_department_review(db, inst, cur, inst.action_count, status)
                db.add(FlowActionLog(instance_id=inst.id, node_instance_id=None, node_key=inst.current_node_key,
                    action="await_admin", actor_id=principal.user_id, comment=status.logs[0]["comment"],
                    form_snapshot={}, created_at=now))
                start_key = "RESUMED"
            if not start_key and inst.business_type == 'salary_adjust' and not assignees:
                raise ApiError('SALARY_APPROVER_REQUIRED', '原审批节点现在没有指定审批人，请联系 HR 核对审批安排。', status=409)
            if not assignees and not start_key:
                assignees = [inst.applicant_id]
            for a in assignees:
                db.add(FlowNodeInstance(
                    instance_id=inst.id, node_key=inst.current_node_key,
                    node_type=cur.get("type"), name=cur.get("name", "审批"),
                    assignee_id=a,
                    need_all_or=cur.get("need_all_or", "any"),
                    min_approvals=cur.get("min_approvals", 1),
                    dedup_key=f"{inst.id}:{inst.current_node_key}:{a}:re:{inst.action_count}",
                    **due_reminder_schedule(cur.get('type'), cur.get('due_reminder'), a),
                ))
            start_key = "RESUMED"  # 标记：不再从头推进
    if start_key is None:
        result = await approval_runtime.advance(
            db, inst, nodes, None, variables,
            action_count=inst.action_count,
        )
        for lg in result.logs:
            db.add(FlowActionLog(
                instance_id=inst.id, node_instance_id=None,
                node_key=lg.get("node_key"),
                action=lg["action"], actor_id=lg.get("actor_id", principal.user_id),
                comment=lg.get("comment"), form_snapshot={},
                created_at=now,
            ))
        await _finish_advance(db, inst, result)

    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=None, node_key=None,
        action="resubmit", actor_id=principal.user_id,
        comment="重新提交", form_snapshot={"status_after": inst.status},
        created_at=now,
    ))
    await _commit_request_write(request, db, principal)
    return {
        "instance_id": inst.id, "status": inst.status,
        "message": ("培训申请已重新提交并预留名额，等待审批。" if inst.business_type == "training"
                    else "申请已重新提交。") if inst.status != "approved" else (
            "申请已通过并生成请假记录；考勤需重新计算。" if inst.business_type == "leave"
            else "申请已通过并补入打卡；考勤需重新计算。" if inst.business_type == "makeup"
            else "合同申请已通过，已登记合同办理结果。" if inst.business_type == "contract"
            else "培训申请已通过，已正式报名。" if inst.business_type == "training"
            else "申请已通过。"),
    }


# ---------- 我的合同 ----------

@router.get("/contracts", response_model=list[dict])
async def my_contracts(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    emp = await _require_employee(db, principal)
    rows = (await db.execute(
        select(Contract).where(Contract.employee_id == emp.id)
        .order_by(Contract.start_date.desc())
    )).scalars().all()
    from app.services.contract_approval import contract_version, employee_terms, terms
    today = date.today()
    return [{
        **employee_terms(terms(c)), "id": c.id, "contract_version": contract_version(c),
        "days_left": (c.end_date - today).days if c.end_date else None,
    } for c in rows]


# ---------- 我的培训 ----------

@router.get("/training", response_model=list[dict])
async def my_training(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    emp = await _require_employee(db, principal)
    rows = (await db.execute(
        select(TrainingEnrollment, TrainingPlan, TrainingCourse)
        .join(TrainingPlan, TrainingPlan.id == TrainingEnrollment.plan_id)
        .join(TrainingCourse, TrainingCourse.id == TrainingPlan.course_id)
        .where(TrainingEnrollment.employee_id == emp.id)
        .order_by(TrainingPlan.training_date.desc())
    )).all()
    return [{
        "enrollment_id": e.id, "course_name": c.name,
        "plan_title": p.title, "training_date": p.training_date.isoformat(),
        "location": p.location, "status": e.status, "score": e.score,
    } for e, p, c in rows]


# ---------- W11：员工端培训（用户反馈④ 培训管理缺少员工端界面） ----------

@router.get("/training/catalog", response_model=list[dict])
async def training_catalog(
    db: DbSession, principal: CurrentPrincipal,
) -> list[dict]:
    """可报名的培训计划列表（已发布、未结束、未满员）。

    员工在此浏览所有开放报名的计划并自主报名——
    此前报名只能由 HR 在后台代操作，员工端没有入口。
    """
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    rows = (await db.execute(
        select(TrainingPlan, TrainingCourse)
        .join(TrainingCourse, TrainingCourse.id == TrainingPlan.course_id)
        .where(
            TrainingPlan.status == "published",
            TrainingPlan.training_date >= date.today(),
        )
        .order_by(TrainingPlan.training_date)
    )).all()

    plan_ids = [p.id for p, _ in rows]
    counts: dict[int, int] = {}
    mine: set[int] = set()
    if plan_ids:
        for plan_id, cnt in (
            await db.execute(
                select(TrainingEnrollment.plan_id, func.count(TrainingEnrollment.id))
                .where(TrainingEnrollment.plan_id.in_(plan_ids))
                .group_by(TrainingEnrollment.plan_id)
            )
        ).all():
            counts[plan_id] = cnt
        for plan_id, in (
            await db.execute(
                select(TrainingEnrollment.plan_id)
                .where(
                    TrainingEnrollment.plan_id.in_(plan_ids),
                    TrainingEnrollment.employee_id == emp.id,
                )
            )
        ).all():
            mine.add(plan_id)

    approval_plans = [plan.id for plan, _ in rows if plan.approval_required]
    held_counts = {}
    held_by_me = set()
    if approval_plans:
        held = select(TrainingReservation.plan_id).where(
            TrainingReservation.plan_id.in_(approval_plans), TrainingReservation.status == "held")
        held_counts = dict((await db.execute(held.add_columns(func.count(TrainingReservation.id))
                                            .group_by(TrainingReservation.plan_id))).all())
        held_by_me = set((await db.scalars(held.where(TrainingReservation.employee_id == emp.id))).all())

    return [{
        "plan_id": p.id,
        "title": p.title,
        "course_name": c.name,
        "description": c.description,
        "lecturer": c.lecturer,
        "duration_hours": str(c.duration_hours),
        "training_date": p.training_date.isoformat(),
        "location": p.location,
        "capacity": p.capacity,
        "enrolled": counts.get(p.id, 0),
        "seats_left": max(0, p.capacity - counts.get(p.id, 0) - held_counts.get(p.id, 0)),
        "approval_required": p.approval_required,
        "reservation_status": "held" if p.id in held_by_me else None,
        "enrolled_by_me": p.id in mine,
    } for p, c in rows]


@router.post("/training/catalog/{plan_id}/self-enroll", status_code=201, response_model=dict)
async def self_enroll(
    plan_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """员工自主报名（幂等：重复报名返回已报名）。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    # 与HR代报名共用计划行锁：等待结束后再核对报名期和剩余名额，
    # 避免两个员工同时占用最后一个名额或沿用等待前的开放状态。
    p = await db.scalar(select(TrainingPlan).where(TrainingPlan.id == plan_id)
        .with_for_update().execution_options(populate_existing=True))
    if p is None or p.status != "published":
        raise NotFound("该培训计划不存在或不在报名期")
    if p.training_date < date.today():
        raise NotFound("该培训已过期，无法报名")

    exists = (await db.execute(
        select(TrainingEnrollment).where(
            TrainingEnrollment.plan_id == plan_id,
            TrainingEnrollment.employee_id == emp.id,
        )
    )).scalar_one_or_none()
    if exists is not None:
        await _commit_request_write(request, db, principal)
        return {"enrollment_id": exists.id, "message": "你已报名过该培训，本次未重复处理。", "idempotent": True}

    if p.approval_required:
        raise ApiError('TRAINING_APPROVAL_REQUIRED', '这项培训需要审批，请在培训工作台提交报名申请。', 409)
    enrolled = (
        await db.execute(
            select(func.count(TrainingEnrollment.id))
            .where(TrainingEnrollment.plan_id == plan_id)
        )
    ).scalar_one()
    if enrolled >= p.capacity:
        raise NotFound(f"名额已满（{p.capacity} 人），请联系 HR。")

    row = TrainingEnrollment(plan_id=plan_id, employee_id=emp.id, status="enrolled")
    db.add(row)
    await _commit_request_write(request, db, principal)
    return {
        "enrollment_id": row.id,
        "message": f"报名成功：{p.title}（{p.training_date} {p.location or ''}）。",
    }


# ---------- W13 反馈⑫⑬：员工端考试入口 ----------

async def _plan_paper(db, plan_id: int) -> ExamPaper | None:
    from app.models.training import PlanExamPaper

    row = (await db.execute(
        select(ExamPaper)
        .join(PlanExamPaper, PlanExamPaper.paper_id == ExamPaper.id)
        .where(PlanExamPaper.plan_id == plan_id)
    )).scalar_one_or_none()
    return row


@router.get("/training/catalog/{plan_id}/exam", response_model=dict)
async def get_my_exam(
    plan_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """我的考试（按计划取挂接试卷）：题目下发（不含答案）+ 我的已交记录。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if p.approval_required and not await seats.enrollment(db, plan_id, emp.id):
        raise ApiError('TRAINING_APPROVAL_REQUIRED', '这项培训需要先通过报名审批，批准后才能参加考试。', 409)
    paper = await _plan_paper(db, plan_id)
    if paper is None:
        raise NotFound("该培训还没有配置考试试卷。")

    import json as _json

    ids = _json.loads(paper.question_ids)
    q_rows = (await db.execute(
        select(ExamQuestion).where(ExamQuestion.id.in_(ids))
    )).scalars().all() if ids else []
    by_id = {q.id: q for q in q_rows}
    questions = []
    for qid in ids:
        q = by_id.get(qid)
        if q is None:
            continue
        # W14 反馈⑨：判断题选项统一 正确/错误（存量题目 options 可能为空或 A/B）
        if q.question_type == "true_false":
            options = ["正确", "错误"]
        else:
            options = _json.loads(q.options) if q.options else None
        questions.append({
            "id": q.id, "question_type": q.question_type, "stem": q.stem,
            "options": options,
        })

    my_latest = (await db.execute(
        select(TrainingExamAttempt)
        .where(
            TrainingExamAttempt.plan_id == plan_id,
            TrainingExamAttempt.employee_id == emp.id,
            TrainingExamAttempt.submitted_at.isnot(None),
        )
        .order_by(TrainingExamAttempt.id.desc())
        .limit(1)
    )).scalar_one_or_none()

    from app.services.training_exams import attempt_result, exam_progress
    progress = await exam_progress(db, p, emp.id)

    return {
        "plan_id": plan_id,
        "plan_title": p.title,
        "paper_id": paper.id,
        "paper_title": paper.title,
        "question_count": len(questions),
        "questions": questions,
        **progress,
        "passing_score": p.passing_score,
        "last_attempt": attempt_result(my_latest, p.show_question_results) if my_latest else None,
    }


class ExamSubmit(BaseModel):
    answers: dict[str, str] = Field(description='答案 {"question_id": "A"}')
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)


@router.post("/training/catalog/{plan_id}/exam/submit", response_model=dict)
async def submit_my_exam(
    plan_id: int, payload: ExamSubmit, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """交卷判分：客观题后端比对答案，成绩回填培训报名记录。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    p = await seats.locked_plan(db, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if p.approval_required and not await seats.enrollment(db, plan_id, emp.id):
        raise ApiError('TRAINING_APPROVAL_REQUIRED', '这项培训需要先通过报名审批，批准后才能参加考试。', 409)
    paper = await _plan_paper(db, plan_id)
    if paper is None:
        raise NotFound("该培训还没有配置考试试卷。")

    from app.services.training_exams import attempt_result, exam_progress
    progress = await exam_progress(db, p, emp.id)
    if progress['exam_passed']:
        raise NotFound('这项考试已经通过，可查看上次的成绩。')
    if progress['attempts_left'] == 0:
        raise NotFound('考试次数已用完。如需补考，请联系培训管理员。')

    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    ids = _json.loads(paper.question_ids)
    q_rows = (await db.execute(
        select(ExamQuestion).where(ExamQuestion.id.in_(ids))
    )).scalars().all()
    answer_map = {q.id: (q.answer or "").strip() for q in q_rows}
    type_map = {q.id: q.question_type for q in q_rows}

    def _norm_answer(qid: int, ans: str) -> str:
        """提交答案规范化（W14 反馈⑨ + W15 反馈④多选归一）：

        - 判断题：对/正确/A→true，错/错误/B→false
        - 多选题：字母排序去重（"BA"/"AB" 均归一为 "AB"）
        - 单选：大写
        """
        a = str(ans).strip()
        if type_map.get(qid) == "true_false":
            au = a.upper()
            if au in {"A", "T", "TRUE", "Y", "YES", "对", "正确"}:
                return "true"
            if au in {"B", "F", "FALSE", "N", "NO", "错", "错误"}:
                return "false"
            return a
        up = a.upper()
        if type_map.get(qid) == "multi" and len(up) > 1:
            return "".join(sorted(set(up)))
        return up

    if not ids or len(set(ids)) != len(ids) or set(ids) != set(answer_map):
        raise NotFound('试卷中的题目不完整，请联系培训管理员核对后再交卷。')
    results = []
    for question_id in ids:
        answer = payload.answers.get(str(question_id), '')
        correct_answer = _norm_answer(question_id, answer_map[question_id])
        is_correct = bool(answer.strip()) and _norm_answer(question_id, answer) == correct_answer
        results.append({'question_id': question_id, 'correct': is_correct})
    correct = sum(item['correct'] for item in results)
    total = len(ids)
    score = round(correct / total * 100) if total else 0

    attempt = TrainingExamAttempt(
        plan_id=plan_id, paper_id=paper.id, employee_id=emp.id,
        answers=_json.dumps(payload.answers, ensure_ascii=False),
        score=score, total_questions=total, correct_count=correct,
        passing_score=p.passing_score, question_results=results if p.show_question_results else None,
        duration_seconds=payload.duration_seconds,
        submitted_at=_dt.now(_tz.utc),
    )
    db.add(attempt)

    # 成绩回填报名记录（若已报名）
    enr = (await db.execute(
        select(TrainingEnrollment).where(
            TrainingEnrollment.plan_id == plan_id,
            TrainingEnrollment.employee_id == emp.id,
        )
    )).scalar_one_or_none()
    if enr is not None:
        enr.score = score
        from app.services.training_learning import issue_eligible_certificates
        await issue_eligible_certificates(db, source='exam_submit', actor_id=principal.user_id, enrollment_id=enr.id)

    await _commit_request_write(request, db, principal)
    return {
        **attempt_result(attempt, p.show_question_results),
        "message": f"交卷成功：{correct}/{total} 题，得分 {score}。",
    }


@router.get('/requests/{instance_id}/public-outing-source')
async def my_public_outing_source(instance_id:int,db:DbSession,principal:CurrentPrincipal):
    emp=await _require_employee(db,principal)
    inst=await db.get(FlowInstance,instance_id)
    if inst is None or inst.applicant_id!=principal.user_id or inst.business_type not in ('outing','business_trip'):
        raise NotFound('申请不存在或无权查看')
    from app.models.approval import PublicOutingApprovalEffect
    from app.models.attendance import AttendanceSpecial
    from app.services.public_outing_completion import view,CompletionError
    effect=await db.get(PublicOutingApprovalEffect,inst.id)
    if effect is None:return dict(verified=False,can_cancel=False,message='未查到这份申请的生效记录。请联系考勤管理员核对原审批和考勤日报。')
    row=await db.get(AttendanceSpecial,effect.special_record_id)
    if row is None or row.employee_id!=emp.id:raise NotFound('原申请员工关联已变化，请联系HR核对')
    try:return await view(db,row,False)
    except CompletionError as exc:raise NotFound(str(exc)) from None
