"""培训计划中已分配的学习任务，以及员工提交、管理员复核的学习记录。"""
from datetime import date, datetime, timezone
from hashlib import sha256
from unicodedata import category
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import exists, select
from typing_extensions import Annotated

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.system import User
from app.models.training import PlanExamPaper, TrainingCourse, TrainingEnrollment, TrainingPlan, TrainingPlanCourse
from app.models.training_learning import (
    TrainingCertificate, TrainingCheckIn, TrainingCourseResource, TrainingLearningAssignment, TrainingLearningPlanPolicy,
    TrainingLearningRecord,
)
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.training_learning import SHANGHAI, assignment_progress, business_date, issue_eligible_certificates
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


class PlanPolicyInput(BaseModel):
    check_in_starts_at: AwareDatetime | None = None
    check_in_ends_at: AwareDatetime | None = None
    certificate_enabled: bool = False
    certificate_requires_minutes: bool = False
    certificate_requires_check_in: bool = False
    certificate_requires_exam: bool = False


class CheckInCorrection(BaseModel):
    attendance_on: date
    note: ShortText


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


def shanghai_timestamp(value):
    return value.astimezone(SHANGHAI) if value is not None else None


def record_payload(record):
    return {
        'id': record.id, 'study_on': record.study_on, 'reported_minutes': record.reported_minutes,
        'detail': record.detail, 'status': record.status, 'effective_minutes': record.effective_minutes,
        'review_note': record.review_note, 'reviewed_at': shanghai_timestamp(record.reviewed_at),
    }


def resource_payload(resource):
    url = resource.url or f'/api/v1/training/courses/{resource.course_id}/learning-resources/{resource.id}/file'
    result = {'id': resource.id, 'course_id': resource.course_id, 'title': resource.title, 'url': url}
    if resource.filename is not None:
        result['filename'] = resource.filename
    return result


def policy_payload(policy):
    if policy is None:
        return PlanPolicyInput().model_dump()
    result = {field: getattr(policy, field) for field in PlanPolicyInput.model_fields}
    for field in ('check_in_starts_at', 'check_in_ends_at'):
        result[field] = shanghai_timestamp(result[field])
    return result


async def attendance_for(db, enrollment_id):
    return await db.scalar(select(TrainingCheckIn).where(TrainingCheckIn.enrollment_id == enrollment_id))


async def listed_materials(db, plan):
    course_ids = select(TrainingPlanCourse.course_id).where(TrainingPlanCourse.plan_id == plan.id)
    resources = await db.scalars(select(TrainingCourseResource).where(
        TrainingCourseResource.withdrawn_at.is_(None),
        (TrainingCourseResource.course_id == plan.course_id) | TrainingCourseResource.course_id.in_(course_ids)
    ).order_by(TrainingCourseResource.course_id, TrainingCourseResource.id))
    return [resource_payload(row) for row in resources]


async def learning_detail(db, entry, plan, assignment, *, managed=False):
    records = []
    progress = None
    if assignment is not None:
        records = await db.scalars(select(TrainingLearningRecord).where(
            TrainingLearningRecord.assignment_id == assignment.id
        ).order_by(TrainingLearningRecord.study_on.desc(), TrainingLearningRecord.id.desc()))
        progress = await assignment_progress(db, assignment, entry)
    policy = await db.get(TrainingLearningPlanPolicy, plan.id)
    check_in = await attendance_for(db, entry.id)
    certificate = await db.scalar(select(TrainingCertificate).where(TrainingCertificate.enrollment_id == entry.id))
    signed = None
    if check_in is not None:
        signed = {'attendance_on': check_in.attendance_on, 'source': check_in.source,
                  'recorded_at': shanghai_timestamp(check_in.recorded_at)}
        if managed:
            operator = await db.get(User, check_in.recorded_by)
            signed.update(note=check_in.note, recorded_by=operator.display_name or operator.username)

    return {
        'assignment': {
            'id': assignment.id, 'assigned_on': assignment.assigned_on, 'due_on': assignment.due_on,
            'requires_attendance': assignment.requires_attendance, 'completed_at': shanghai_timestamp(assignment.completed_at),
        } if assignment is not None else None,
        'plan_title': plan.title, 'training_date': plan.training_date, 'plan_status': plan.status,
        'policy': policy_payload(policy),
        'progress': progress,
        'records': [record_payload(record) for record in records],
        'materials': await listed_materials(db, plan),
        'check_in': signed,
        'certificate': {
            'number': certificate.certificate_no, 'training_title': certificate.training_title,
            'employee_name': certificate.employee_name, 'effective_minutes': certificate.effective_minutes,
            'issued_at': shanghai_timestamp(certificate.issued_at), 'issued_on': business_date(certificate.issued_at),
        } if certificate else None,
    }


@router.get('/training/enrollments/{enrollment_id}/learning')
async def admin_learning(enrollment_id: int, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, READ)
    entry = await enrollment_context(db, principal, enrollment_id, own=False)
    plan = await db.get(TrainingPlan, entry.plan_id)
    return await learning_detail(db, entry, plan, await assignment_for(db, entry.id), managed=True)


@router.put('/training/enrollments/{enrollment_id}/learning')
async def assign_learning(enrollment_id: int, payload: AssignmentInput, request: Request,
                          db: DbSession, principal: CurrentPrincipal):
    entry, plan = await lock_context(db, principal, request, enrollment_id, own=False)
    assignment = await assignment_for(db, entry.id)
    if assignment is not None:
        if any(getattr(assignment, field) != value for field, value in payload.model_dump().items()):
            raise ApiError('TRAINING_TASK_ALREADY_ASSIGNED', '此员工的学习任务已分配，请先查看原要求。', 409)
        return await learning_detail(db, entry, plan, assignment, managed=True)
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
    await issue_eligible_certificates(db, source='assignment', actor_id=principal.user_id, enrollment_id=entry.id)
    await db.commit()
    return await learning_detail(db, entry, plan, assignment, managed=True)


@router.get('/my/training/learning')
async def my_learning_tasks(db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, PORTAL)
    if principal.employee_id is None:
        raise Forbidden(PORTAL, '请使用关联员工的账号登录员工中心。')
    rows = (await db.execute(select(
        TrainingEnrollment.id.label('enrollment_id'), TrainingPlan.title.label('plan_title'),
        TrainingLearningAssignment.assigned_on, TrainingLearningAssignment.due_on,
        TrainingLearningAssignment.completed_at, TrainingPlan.status.label('plan_status'),
    ).join(TrainingPlan, TrainingPlan.id == TrainingEnrollment.plan_id).outerjoin(
        TrainingLearningAssignment, TrainingLearningAssignment.enrollment_id == TrainingEnrollment.id
    ).where(TrainingEnrollment.employee_id == principal.employee_id).order_by(
        TrainingLearningAssignment.due_on.nulls_last(), TrainingPlan.training_date.desc(), TrainingEnrollment.id.desc()
    ))).mappings().all()
    return [dict(row) for row in rows]


@router.get('/my/training/learning/{enrollment_id}')
async def my_learning(enrollment_id: int, db: DbSession, principal: CurrentPrincipal):
    entry = await enrollment_context(db, principal, enrollment_id, own=True)
    plan = await db.get(TrainingPlan, entry.plan_id)
    return await learning_detail(db, entry, plan, await assignment_for(db, entry.id))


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
    await issue_eligible_certificates(db, source='record_review', actor_id=principal.user_id, enrollment_id=entry.id)
    await db.commit()
    return record_payload(record)


@router.post('/training/enrollments/{enrollment_id}/learning/complete')
async def complete_training_learning(enrollment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    entry, plan = await lock_context(db, principal, request, enrollment_id, own=False)
    assignment = await required_assignment(db, entry.id)
    if assignment.completed_at is not None:
        return await learning_detail(db, entry, plan, assignment, managed=True)
    progress = await assignment_progress(db, assignment, entry)
    if progress['effective_minutes'] < assignment.target_minutes:
        raise ApiError('TRAINING_LEARNING_NOT_COMPLETE', '经复核的学习分钟还未达到任务目标。', 409)
    if assignment.requires_attendance and not await db.scalar(select(TrainingCheckIn.id).where(
        TrainingCheckIn.enrollment_id == entry.id,
    )):
        raise ApiError('TRAINING_CHECK_IN_REQUIRED', '此任务还缺少签到记录。', 409)
    assignment.completed_at = datetime.now(SHANGHAI)
    assignment.completed_by = principal.user_id
    await issue_eligible_certificates(db, source='completion', actor_id=principal.user_id, enrollment_id=entry.id)
    await db.commit()
    return await learning_detail(db, entry, plan, assignment, managed=True)


@router.get('/training/plans/{plan_id}/learning-policy')
async def training_learning_policy(plan_id: int, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, READ)
    if await db.get(TrainingPlan, plan_id) is None:
        raise NotFound('培训计划不存在。')
    can_configure = principal.has_permission(WRITE) and (await employee_access(db, principal)).unrestricted
    return {**policy_payload(await db.get(TrainingLearningPlanPolicy, plan_id)), 'can_configure': can_configure}


@router.put('/training/plans/{plan_id}/learning-policy')
async def save_training_learning_policy(plan_id: int, payload: PlanPolicyInput, request: Request,
                                        db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, WRITE)
    plan = await locked_plan(db, plan_id)
    await current_login(request, db, lock=True)
    if not (await employee_access(db, principal)).unrestricted:
        raise Forbidden(WRITE, '修改培训计划的签到和发证要求，需要全公司人员范围。')
    if plan is None:
        raise NotFound('培训计划不存在。')
    starts, ends = payload.check_in_starts_at, payload.check_in_ends_at
    if (starts is None) != (ends is None) or (starts is not None and starts >= ends):
        raise ApiError('TRAINING_CHECK_IN_WINDOW_INVALID', '请同时填写签到开始和结束时间，且结束须晚于开始。', 422)
    conditions = (payload.certificate_requires_minutes, payload.certificate_requires_check_in, payload.certificate_requires_exam)
    if payload.certificate_enabled and not any(conditions):
        raise ApiError('TRAINING_CERTIFICATE_CONDITION_REQUIRED', '请至少勾选一项证书发放条件。', 422)
    if payload.certificate_enabled and payload.certificate_requires_check_in and starts is None:
        raise ApiError('TRAINING_CHECK_IN_WINDOW_REQUIRED', '证书要求签到，请先填写可签到的开始和结束时间。', 422)
    if payload.certificate_enabled and payload.certificate_requires_exam and not await db.scalar(select(
        PlanExamPaper.paper_id,
    ).where(PlanExamPaper.plan_id == plan.id)):
        raise ApiError('TRAINING_CERTIFICATE_EXAM_REQUIRED', '证书要求通过考试，请先为计划关联试卷。', 422)

    policy = await db.get(TrainingLearningPlanPolicy, plan.id)
    if policy is None:
        policy = TrainingLearningPlanPolicy(plan_id=plan.id)
        db.add(policy)
    for field, value in payload.model_dump().items():
        setattr(policy, field, value)
    policy.changed_by = principal.user_id
    policy.changed_at = datetime.now(SHANGHAI)
    await issue_eligible_certificates(db, source='plan_policy', actor_id=principal.user_id, plan_id=plan.id)
    await db.commit()
    return {**policy_payload(policy), 'can_configure': True}


@router.post('/my/training/learning/{enrollment_id}/check-in')
async def my_training_check_in(enrollment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    entry, plan = await lock_context(db, principal, request, enrollment_id, own=True)
    assignment = await assignment_for(db, entry.id)
    if await attendance_for(db, entry.id):
        return await learning_detail(db, entry, plan, assignment)
    policy = await db.get(TrainingLearningPlanPolicy, plan.id)
    now = datetime.now(SHANGHAI)
    if policy is None or policy.check_in_starts_at is None or not policy.check_in_starts_at <= now < policy.check_in_ends_at:
        raise ApiError('TRAINING_CHECK_IN_CLOSED', '当前不在可签到时段。错过签到请联系培训管理员。', 409)
    db.add(TrainingCheckIn(enrollment_id=entry.id, source='employee', attendance_on=now.date(),
                           recorded_at=now, recorded_by=principal.user_id))
    await issue_eligible_certificates(db, source='check_in', actor_id=principal.user_id, enrollment_id=entry.id)
    await db.commit()
    return await learning_detail(db, entry, plan, assignment)


@router.post('/training/enrollments/{enrollment_id}/learning/check-in-correction')
async def correct_training_check_in(enrollment_id: int, payload: CheckInCorrection, request: Request,
                                    db: DbSession, principal: CurrentPrincipal):
    entry, plan = await lock_context(db, principal, request, enrollment_id, own=False)
    assignment = await assignment_for(db, entry.id)
    prior = await attendance_for(db, entry.id)
    if prior is not None:
        if prior.source == 'administrator' and prior.attendance_on == payload.attendance_on and prior.note == payload.note:
            return await learning_detail(db, entry, plan, assignment, managed=True)
        raise ApiError('TRAINING_CHECK_IN_ALREADY_RECORDED', '已有签到记录，请查看原办理结果。', 409)
    policy = await db.get(TrainingLearningPlanPolicy, plan.id)
    now = datetime.now(SHANGHAI)
    if policy is None or policy.check_in_ends_at is None or now < policy.check_in_ends_at:
        raise ApiError('TRAINING_CHECK_IN_CORRECTION_NOT_OPEN', '已设置的签到时段结束后才可补登。', 409)
    start_day = business_date(policy.check_in_starts_at)
    end_day = business_date(policy.check_in_ends_at)
    if not start_day <= payload.attendance_on <= end_day:
        raise ApiError('TRAINING_CHECK_IN_DATE_INVALID', '补登日期须在已设置的签到时段覆盖日期内。', 422)
    db.add(TrainingCheckIn(enrollment_id=entry.id, source='administrator', attendance_on=payload.attendance_on,
                           recorded_at=now, recorded_by=principal.user_id, note=payload.note))
    await issue_eligible_certificates(db, source='check_in_correction', actor_id=principal.user_id, enrollment_id=entry.id)
    await db.commit()
    return await learning_detail(db, entry, plan, assignment, managed=True)


@router.get('/training/courses/{course_id}/learning-resources')
async def course_resources(course_id: int, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, READ)
    if await db.get(TrainingCourse, course_id) is None:
        raise NotFound('培训课程不存在。')
    rows = await db.scalars(select(TrainingCourseResource).where(
        TrainingCourseResource.course_id == course_id, TrainingCourseResource.withdrawn_at.is_(None),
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
        TrainingCourseResource.withdrawn_at.is_(None),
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


MAX_COURSE_FILE = 16 * 1024 * 1024
RESOURCE_MISSING = '这份课件已撤下，或当前账号不能查看。'


@router.post('/training/courses/{course_id}/learning-resources/files')
async def upload_course_file(course_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
                             title: Annotated[str, Form(min_length=1, max_length=128)],
                             file: Annotated[UploadFile, File()]):
    require_permission(principal, WRITE)
    title = title.strip()
    filename = (file.filename or '').strip()
    if (not title or not filename or filename in {'.', '..'} or len(filename) > 255
            or '/' in filename or chr(92) in filename or any(category(c).startswith('C') for c in filename)):
        raise ApiError('COURSE_FILE_NAME_INVALID', '请填写课件名称，并选择文件名完整的课件。', 422)
    content = await file.read(MAX_COURSE_FILE + 1)
    if not content or len(content) > MAX_COURSE_FILE:
        raise ApiError('COURSE_FILE_SIZE_INVALID', '请选择有内容且不超过 16 MB 的课件。较大的资料可填写课件链接。', 422)
    if await db.scalar(select(TrainingCourse.id).where(TrainingCourse.id == course_id).with_for_update()) is None:
        raise NotFound('培训课程不存在。')
    await current_login(request, db, lock=True)
    digest = sha256(content).hexdigest()
    row = await db.scalar(select(TrainingCourseResource).where(
        TrainingCourseResource.course_id == course_id, TrainingCourseResource.file_sha256 == digest,
        TrainingCourseResource.withdrawn_at.is_(None), TrainingCourseResource.title == title,
        TrainingCourseResource.filename == filename,
    ))
    if row is None:
        row = TrainingCourseResource(course_id=course_id, title=title, filename=filename,
            file_sha256=digest, file_content=content, created_by=principal.user_id)
        db.add(row)
        await db.flush()
    result = resource_payload(row)
    await db.commit()
    return result


@router.get('/training/courses/{course_id}/learning-resources/{resource_id}/file')
async def download_course_file(course_id: int, resource_id: int, db: DbSession, principal: CurrentPrincipal):
    query = select(TrainingCourseResource.filename, TrainingCourseResource.file_content).where(
        TrainingCourseResource.id == resource_id, TrainingCourseResource.course_id == course_id,
        TrainingCourseResource.filename.is_not(None), TrainingCourseResource.withdrawn_at.is_(None),
    )
    if not principal.has_permission(READ):
        if not principal.has_permission(PORTAL) or principal.employee_id is None:
            raise NotFound(RESOURCE_MISSING)
        matching_plans = select(TrainingPlanCourse.plan_id).where(TrainingPlanCourse.course_id == course_id)
        enrollment = select(TrainingEnrollment.id).join(TrainingPlan, TrainingPlan.id == TrainingEnrollment.plan_id).where(
            TrainingEnrollment.employee_id == principal.employee_id, TrainingPlan.status.in_(('published', 'closed', 'done')),
            TrainingEnrollment.status.in_(('enrolled', 'attended', 'absent', 'completed')),
            (TrainingPlan.course_id == course_id) | TrainingPlan.id.in_(matching_plans))
        query = query.where(exists(enrollment))
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise NotFound(RESOURCE_MISSING)
    return Response(content=row.file_content, media_type='application/octet-stream', headers={
        'Content-Disposition': "attachment; filename*=UTF-8''" + quote(row.filename, safe=''),
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
    })


class ResourceTitle(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


async def editable_resource(db, principal, request, course_id, resource_id):
    require_permission(principal, WRITE)
    resource = await db.scalar(select(TrainingCourseResource).where(
        TrainingCourseResource.id == resource_id, TrainingCourseResource.course_id == course_id,
        TrainingCourseResource.withdrawn_at.is_(None)).with_for_update())
    if resource is None:
        raise NotFound(RESOURCE_MISSING)
    await current_login(request, db, lock=True)
    return resource


@router.patch('/training/courses/{course_id}/learning-resources/{resource_id}')
async def rename_resource(course_id: int, resource_id: int, payload: ResourceTitle, request: Request,
                          db: DbSession, principal: CurrentPrincipal):
    row = await editable_resource(db, principal, request, course_id, resource_id)
    row.title = payload.title
    result = resource_payload(row)
    await db.commit()
    return result


@router.delete('/training/courses/{course_id}/learning-resources/{resource_id}', status_code=204)
async def withdraw_resource(course_id: int, resource_id: int, request: Request,
                            db: DbSession, principal: CurrentPrincipal):
    row = await editable_resource(db, principal, request, course_id, resource_id)
    row.withdrawn_at = datetime.now(timezone.utc)
    await db.commit()
    return Response(status_code=204)
