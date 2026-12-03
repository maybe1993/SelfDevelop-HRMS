"""分配、达成和已复核学时的统一读取规则。"""
from datetime import date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import Date, cast, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from app.models.system import Employee
from app.models.training import TrainingEnrollment, TrainingExamAttempt, TrainingPlan
from app.models.training_learning import (
    TrainingCertificate, TrainingCheckIn, TrainingLearningAssignment, TrainingLearningPlanPolicy, TrainingLearningRecord,
)

SHANGHAI = ZoneInfo('Asia/Shanghai')


def business_date(at=None):
    return (at or datetime.now(SHANGHAI)).astimezone(SHANGHAI).date()


def _exam_facts(assignment, enrollment, end):
    attempt = TrainingExamAttempt
    submitted_on = cast(func.timezone('Asia/Shanghai', attempt.submitted_at), Date)
    query = select(attempt.id).where(
        attempt.employee_id == enrollment.employee_id,
        attempt.plan_id == enrollment.plan_id,
        attempt.submitted_at.is_not(None),
        attempt.submitted_at >= assignment.assigned_at,
        submitted_on <= end,
    )
    passed = query.where(attempt.passing_score.is_not(None), attempt.score >= attempt.passing_score)
    return exists(query), exists(passed)


def _effective_minutes(assignment_id, end):
    return select(func.coalesce(func.sum(TrainingLearningRecord.effective_minutes), 0)).where(
        TrainingLearningRecord.assignment_id == assignment_id,
        TrainingLearningRecord.status == 'confirmed',
        TrainingLearningRecord.study_on <= end,
        cast(func.timezone('Asia/Shanghai', TrainingLearningRecord.reviewed_at), Date) <= end,
    )


async def assignment_progress(db, assignment, enrollment):
    end = business_date()
    attempted, passed = _exam_facts(assignment, enrollment, end)
    exam = (await db.execute(select(attempted, passed))).one()
    minutes = await db.scalar(_effective_minutes(assignment.id, end))
    return {
        'completed': assignment.completed_at is not None,
        'exam_required': assignment.exam_required,
        'exam_attempted': bool(exam[0]) if assignment.exam_required else None,
        'exam_passed': bool(exam[1]) if assignment.exam_required else None,
        'target_minutes': assignment.target_minutes,
        'effective_minutes': minutes,
    }


async def training_learning_facts(db, employee_ids, start: date, end: date) -> list[dict]:
    """调用方先核对人员范围。周期两端均包含，按上海业务日期核对分配、完成、交卷及复核学时。"""
    employees = tuple(set(employee_ids))
    if not employees or start > end:
        return []
    assignment, enrollment = TrainingLearningAssignment, TrainingEnrollment
    attempted, passed = _exam_facts(assignment, enrollment, end)
    completed_on = cast(func.timezone('Asia/Shanghai', assignment.completed_at), Date)
    rows = (await db.execute(select(
        assignment.id.label('assignment_id'), enrollment.employee_id, enrollment.plan_id, assignment.assigned_on,
        func.coalesce(completed_on <= end, False).label('completed'), assignment.exam_required,
        attempted.label('exam_attempted'), passed.label('exam_passed'), assignment.target_minutes,
        _effective_minutes(assignment.id, end).correlate(assignment).scalar_subquery().label('effective_minutes'),
    ).join(enrollment, enrollment.id == assignment.enrollment_id).where(
        enrollment.employee_id.in_(employees), assignment.assigned_on.between(start, end),
    ).order_by(enrollment.employee_id, assignment.id))).mappings().all()
    return [dict(row) if row['exam_required'] else dict(row, exam_attempted=None, exam_passed=None) for row in rows]


async def issue_eligible_certificates(
    db, *, source, actor_id=None, enrollment_id=None, plan_id=None, limit=100,
):
    """实际办理与定期复核共用发证判断，数据库保证一次培训报名只发一份。"""
    await db.flush()
    assignment, enrollment, policy = TrainingLearningAssignment, TrainingEnrollment, TrainingLearningPlanPolicy
    today = business_date()
    effective = _effective_minutes(assignment.id, today).correlate(assignment).scalar_subquery()
    attempt = TrainingExamAttempt
    passed = exists(select(attempt.id).where(
        attempt.employee_id == enrollment.employee_id, attempt.plan_id == enrollment.plan_id,
        attempt.submitted_at >= enrollment.created_at, attempt.passing_score.is_not(None),
        attempt.score >= attempt.passing_score,
    ))
    signed_in = exists(select(TrainingCheckIn.id).where(TrainingCheckIn.enrollment_id == enrollment.id))
    issued = exists(select(TrainingCertificate.id).where(TrainingCertificate.enrollment_id == enrollment.id))
    eligible = (
        select(enrollment.id.label('enrollment_id'), assignment.target_minutes,
               TrainingPlan.title, Employee.name, effective.label('minutes'),
               policy.certificate_requires_minutes, policy.certificate_requires_check_in,
               policy.certificate_requires_exam)
        .select_from(enrollment)
        .outerjoin(assignment, enrollment.id == assignment.enrollment_id)
        .join(TrainingPlan, TrainingPlan.id == enrollment.plan_id)
        .join(policy, policy.plan_id == TrainingPlan.id)
        .join(Employee, Employee.id == enrollment.employee_id)
        .where(
            TrainingPlan.status == 'published', policy.certificate_enabled.is_(True), ~issued,
            or_(policy.certificate_requires_minutes.is_(False), effective >= assignment.target_minutes),
            or_(policy.certificate_requires_check_in.is_(False), signed_in),
            or_(policy.certificate_requires_exam.is_(False), passed),
        )
        .order_by(TrainingPlan.id, enrollment.id)
        .limit(limit)
    )
    if enrollment_id is not None:
        eligible = eligible.where(enrollment.id == enrollment_id)
    if plan_id is not None:
        eligible = eligible.where(TrainingPlan.id == plan_id)
    if source == 'scheduled':
        eligible = eligible.with_for_update(of=TrainingPlan, skip_locked=True)
    issue_count = 0
    for row in (await db.execute(eligible)).mappings():
        statement = insert(TrainingCertificate).values(
            enrollment_id=row['enrollment_id'], certificate_no='TRN-'+uuid4().hex.upper(),
            training_title=row['title'], employee_name=row['name'], effective_minutes=row['minutes'],
            triggering_user_id=actor_id, issued_from=source,
            issue_conditions={
                'requires_minutes': row['certificate_requires_minutes'],
                'requires_check_in': row['certificate_requires_check_in'],
                'requires_exam': row['certificate_requires_exam'],
                'target_minutes': row['target_minutes'],
            },
        ).on_conflict_do_nothing(index_elements=['enrollment_id']).returning(TrainingCertificate.id)
        if await db.scalar(statement) is not None:
            issue_count += 1
    return issue_count


async def review_due_training_certificates(factory):
    async with factory.begin() as db:
        if not await db.scalar(text("SELECT to_regclass('public.training_learning_plan_policy') IS NOT NULL")):
            return 0
        return await issue_eligible_certificates(db, source='scheduled')
