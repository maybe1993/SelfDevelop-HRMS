"""培训计划中已分配的学习任务，以及员工提交、管理员复核的学习记录。"""
from datetime import date, datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from typing_extensions import Annotated

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.system import Employee
from app.models.training import PlanExamPaper, TrainingCourse, TrainingEnrollment, TrainingPlan, TrainingPlanCourse
from app.models.training_learning import (
    TrainingCertificate, TrainingCheckIn, TrainingCourseResource, TrainingLearningAssignment, TrainingLearningRecord,
)
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.training_learning import SHANGHAI, assignment_progress, business_date
from app.services.training_reservations import locked_plan

router = APIRouter(prefix='/api/v1', tags=['training'])
READ = 'training:read'
WRITE = 'training:write'
PORTAL = 'portal:access'
NOT_FOUND = '培训任务不存在或当前没有办理权限。'
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class AssignmentInput(BaseModel):
    target_minutes: int = Field(ge=1, le=100_000)
    due_on: date
    requires_attendance: bool = False


class RecordInput(BaseModel):
    study_on: date
    minutes: int = Field(ge=1, le=1440)
    detail: ShortText


class ReviewInput(BaseModel):
    effective_minutes: int | None = Field(default=None, ge=1, le=1440)
    note: ShortText


class ResourceInput(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]


def require_permission(principal, permission):
    if not principal.has_permission(permission):
        raise Forbidden(permission)


def ensure_open(plan):
    if plan.status != 'published':
        raise ApiError('TRAINING_NOT_PUBLISHED', '该培训计划当前不能办理学习任务。', 409)


async def enrollment_context(db, principal, enrollment_id, *, own):
    access = None if own else await employee_access(db, principal)
    query = select(TrainingEnrollment).where(TrainingEnrollment.id == enrollment_id)
    if own:
        require_permission(principal, PORTAL)
        if principal.employee_id is None:
            raise Forbidden(PORTAL, '请使用关联员工的账号登录员工中心。')
        query = query.where(TrainingEnrollment.employee_id == principal.employee_id)
    else:
        query = query.where(TrainingEnrollment.employee_id.in_(access.employee_ids()))
    entry = await db.scalar(query)
    if entry is None:
        raise NotFound(NOT_FOUND)
    return entry


async def lock_context(db, principal, request, enrollment_id, *, own):
    if not own:
        require_permission(principal, WRITE)
    entry = await enrollment_context(db, principal, enrollment_id, own=own)
    await lock_employees(db, [entry.employee_id], no_key=True)
    plan = await locked_plan(db, entry.plan_id)
    await db.execute(select(TrainingEnrollment.id).where(TrainingEnrollment.id == enrollment_id).with_for_update())
    await current_login(request, db, lock=True)
    entry = await enrollment_context(db, principal, enrollment_id, own=own)
    if plan is None:
        raise NotFound(NOT_FOUND)
    ensure_open(plan)
    return entry, plan


async def assignment_for(db, enrollment_id):
    return await db.scalar(select(TrainingLearningAssignment).where(
        TrainingLearningAssignment.enrollment_id == enrollment_id,
    ))


async def required_assignment(db, enrollment_id):
    assignment = await assignment_for(db, enrollment_id)
    if assignment is None:
        raise NotFound(NOT_FOUND)
    return assignment


def record_payload(record):
    return {
        'id': record.id, 'study_on': record.study_on, 'reported_minutes': record.reported_minutes,
        'detail': record.detail, 'status': record.status, 'effective_minutes': record.effective_minutes,
        'review_note': record.review_note, 'reviewed_at': record.reviewed_at,
    }


def resource_payload(resource):
    return {'id': resource.id, 'course_id': resource.course_id, 'title': resource.title, 'url': resource.url}


async def listed_materials(db, plan):
    course_ids = select(TrainingPlanCourse.course_id).where(TrainingPlanCourse.plan_id == plan.id)
    resources = await db.scalars(select(TrainingCourseResource).where(
        (TrainingCourseResource.course_id == plan.course_id) | TrainingCourseResource.course_id.in_(course_ids)
    ).order_by(TrainingCourseResource.course_id, TrainingCourseResource.id))
    return [resource_payload(row) for row in resources]


async def learning_detail(db, entry, plan, assignment):
    if assignment is None:
        return {'assignment': None, 'plan_status': plan.status}

    records = await db.scalars(select(TrainingLearningRecord).where(
        TrainingLearningRecord.assignment_id == assignment.id
    ).order_by(TrainingLearningRecord.study_on.desc(), TrainingLearningRecord.id.desc()))
    check_in = await db.scalar(select(TrainingCheckIn).where(TrainingCheckIn.assignment_id == assignment.id))
    certificate = await db.scalar(select(TrainingCertificate).where(TrainingCertificate.assignment_id == assignment.id))
    progress = await assignment_progress(db, assignment, entry)

    return {
        'assignment': {
            'id': assignment.id, 'assigned_on': assignment.assigned_on, 'due_on': assignment.due_on,
            'requires_attendance': assignment.requires_attendance, 'completed_at': assignment.completed_at,
        },
        'plan_title': plan.title, 'training_date': plan.training_date, 'plan_status': plan.status,
        'progress': progress,
        'records': [record_payload(record) for record in records],
        'materials': await listed_materials(db, plan),
        'check_in': {'attendance_on': check_in.attendance_on, 'source': check_in.source} if check_in else None,
        'certificate': {
            'number': certificate.certificate_no, 'training_title': certificate.training_title,
            'employee_name': certificate.employee_name, 'effective_minutes': certificate.effective_minutes,
            'issued_at': certificate.issued_at,
        } if certificate else None,
    }


@router.get('/training/enrollments/{enrollment_id}/learning')
async def admin_learning(enrollment_id: int, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, READ)
    entry = await enrollment_context(db, principal, enrollment_id, own=False)
    plan = await db.get(TrainingPlan, entry.plan_id)
    return await learning_detail(db, entry, plan, await assignment_for(db, entry.id))


@router.put('/training/enrollments/{enrollment_id}/learning')
async def assign_learning(enrollment_id: int, payload: AssignmentInput, request: Request,
                          db: DbSession, principal: CurrentPrincipal):
    entry, plan = await lock_context(db, principal, request, enrollment_id, own=False)
    assignment = await assignment_for(db, entry.id)
    if assignment is not None:
        if any(getattr(assignment, field) != value for field, value in payload.model_dump().items()):
            raise ApiError('TRAINING_TASK_ALREADY_ASSIGNED', '此员工的学习任务已分配，请先查看原要求。', 409)
        return await learning_detail(db, entry, plan, assignment)
    now = datetime.now(SHANGHAI)
    today = now.date()
    if payload.due_on < today:
        raise ApiError('TRAINING_DUE_INVALID', '截止日期不能早于分配日期。', 422)
    paper_id = await db.scalar(select(PlanExamPaper.paper_id).where(PlanExamPaper.plan_id == plan.id))
    assignment = TrainingLearningAssignment(
        enrollment_id=entry.id, assigned_by=principal.user_id, assigned_on=today, assigned_at=now,
        exam_required=paper_id is not None,
        **payload.model_dump(),
    )
    db.add(assignment)
    await db.flush()
    await db.commit()
    return await learning_detail(db, entry, plan, assignment)


@router.get('/my/training/learning')
async def my_learning_tasks(db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, PORTAL)
    if principal.employee_id is None:
        raise Forbidden(PORTAL, '请使用关联员工的账号登录员工中心。')
    rows = (await db.execute(select(
        TrainingEnrollment.id.label('enrollment_id'), TrainingPlan.title.label('plan_title'),
        TrainingLearningAssignment.assigned_on, TrainingLearningAssignment.due_on,
        TrainingLearningAssignment.completed_at, TrainingPlan.status.label('plan_status'),
    ).join(TrainingPlan, TrainingPlan.id == TrainingEnrollment.plan_id).join(
        TrainingLearningAssignment, TrainingLearningAssignment.enrollment_id == TrainingEnrollment.id
    ).where(TrainingEnrollment.employee_id == principal.employee_id).order_by(
        TrainingLearningAssignment.due_on, TrainingLearningAssignment.id
    ))).mappings().all()
    return [dict(row) for row in rows]


@router.get('/my/training/learning/{enrollment_id}')
async def my_learning(enrollment_id: int, db: DbSession, principal: CurrentPrincipal):
    entry = await enrollment_context(db, principal, enrollment_id, own=True)
    plan = await db.get(TrainingPlan, entry.plan_id)
    return await learning_detail(db, entry, plan, await required_assignment(db, entry.id))


@router.post('/my/training/learning/{enrollment_id}/records')
async def report_learning(enrollment_id: int, payload: RecordInput, request: Request,
                          db: DbSession, principal: CurrentPrincipal):
    entry, _ = await lock_context(db, principal, request, enrollment_id, own=True)
    assignment = await required_assignment(db, entry.id)
    if not assignment.assigned_on <= payload.study_on <= min(assignment.due_on, business_date()):
        raise ApiError('TRAINING_STUDY_DATE_INVALID', '学习日期须在已发生的任务有效日期内。', 422)
    prior = await db.scalar(select(TrainingLearningRecord).where(
        TrainingLearningRecord.assignment_id == assignment.id,
        TrainingLearningRecord.study_on == payload.study_on,
        TrainingLearningRecord.status.in_(('pending', 'confirmed')),
    ))
    if prior is not None:
        if prior.reported_minutes == payload.minutes and prior.detail == payload.detail:
            return record_payload(prior)
        raise ApiError('TRAINING_STUDY_DAY_EXISTS', '这一天已有待复核或已确认记录，请先查看原记录。', 409)

    record = TrainingLearningRecord(
        assignment_id=assignment.id, study_on=payload.study_on, reported_minutes=payload.minutes,
        detail=payload.detail, submitted_by=principal.user_id,
    )
    db.add(record)
    await db.flush()
    await db.commit()
    return record_payload(record)


@router.post('/training/enrollments/{enrollment_id}/learning/records/{record_id}/review')
async def review_learning(enrollment_id: int, record_id: int, payload: ReviewInput, request: Request,
                          db: DbSession, principal: CurrentPrincipal):
    entry, _ = await lock_context(db, principal, request, enrollment_id, own=False)
    assignment = await required_assignment(db, entry.id)
    record = await db.scalar(select(TrainingLearningRecord).where(
        TrainingLearningRecord.id == record_id, TrainingLearningRecord.assignment_id == assignment.id,
    ))
    if record is None:
        raise NotFound(NOT_FOUND)
    if record.submitted_by == principal.user_id:
        raise Forbidden(WRITE, '请由其他培训管理员复核这条学习记录。')
    status = 'confirmed' if payload.effective_minutes is not None else 'rejected'
    if record.status != 'pending':
        if record.effective_minutes == payload.effective_minutes and record.review_note == payload.note:
            return record_payload(record)
        raise ApiError('TRAINING_STUDY_ALREADY_REVIEWED', '该记录已复核，请先查看原结果。', 409)
    if payload.effective_minutes is not None and payload.effective_minutes > record.reported_minutes:
        raise ApiError('TRAINING_STUDY_MINUTES_INVALID', '有效学习分钟不能超过申报分钟。', 422)
    record.status = status
    record.effective_minutes = payload.effective_minutes
    record.reviewed_at = datetime.now(SHANGHAI)
    record.reviewed_by = principal.user_id
    record.review_note = payload.note
    await db.commit()
    return record_payload(record)


@router.post('/training/enrollments/{enrollment_id}/learning/complete')
async def complete_training_learning(enrollment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    entry, plan = await lock_context(db, principal, request, enrollment_id, own=False)
    assignment = await required_assignment(db, entry.id)
    if assignment.completed_at is not None:
        return await learning_detail(db, entry, plan, assignment)
    progress = await assignment_progress(db, assignment, entry)
    if progress['effective_minutes'] < assignment.target_minutes:
        raise ApiError('TRAINING_LEARNING_NOT_COMPLETE', '经复核的学习分钟还未达到任务目标。', 409)
    if assignment.requires_attendance and not await db.scalar(select(TrainingCheckIn.id).where(
        TrainingCheckIn.assignment_id == assignment.id,
    )):
        raise ApiError('TRAINING_CHECK_IN_REQUIRED', '此任务还缺少签到记录。', 409)
    assignment.completed_at = datetime.now(SHANGHAI)
    assignment.completed_by = principal.user_id
    await db.commit()
    return await learning_detail(db, entry, plan, assignment)


@router.get('/training/courses/{course_id}/learning-resources')
async def course_resources(course_id: int, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, READ)
    if await db.get(TrainingCourse, course_id) is None:
        raise NotFound('培训课程不存在。')
    rows = await db.scalars(select(TrainingCourseResource).where(
        TrainingCourseResource.course_id == course_id,
    ).order_by(TrainingCourseResource.id))
    return [resource_payload(row) for row in rows]


@router.post('/training/courses/{course_id}/learning-resources')
async def add_course_resource(course_id: int, payload: ResourceInput, request: Request,
                              db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, WRITE)
    try:
        url = urlsplit(payload.url)
        if url.scheme not in {'http', 'https'} or not url.hostname or url.username or url.password:
            raise ValueError()
    except ValueError:
        raise ApiError('TRAINING_RESOURCE_URL_INVALID', '请输入可打开的 HTTP 或 HTTPS 课件链接。', 422) from None
    course = await db.scalar(select(TrainingCourse).where(TrainingCourse.id == course_id).with_for_update())
    if course is None:
        raise NotFound('培训课程不存在。')
    await current_login(request, db, lock=True)
    previous = await db.scalar(select(TrainingCourseResource).where(
        TrainingCourseResource.course_id == course_id, TrainingCourseResource.url == payload.url,
    ))
    if previous is not None:
        return resource_payload(previous)
    resource = TrainingCourseResource(
        course_id=course_id, title=payload.title, url=payload.url, created_by=principal.user_id,
    )
    db.add(resource)
    await db.flush()
    await db.commit()
    return resource_payload(resource)
