"""分配、达成和已复核学时的统一读取规则。"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import Date, cast, exists, func, select

from app.models.training import TrainingEnrollment, TrainingExamAttempt
from app.models.training_learning import TrainingLearningAssignment, TrainingLearningRecord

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
