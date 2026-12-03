"""按交卷时的及格线保留成绩；额外机会只属于同一计划的这一名员工。"""
from sqlalchemy import func, select

from app.models.training import TrainingExamAttempt, TrainingExamRetry


async def exam_progress(db, plan, employee_id):
    attempt = TrainingExamAttempt
    submitted = (attempt.plan_id == plan.id, attempt.employee_id == employee_id,
                 attempt.submitted_at.is_not(None))
    used, passed = (await db.execute(select(
        func.count(attempt.id),
        func.count(attempt.id).filter(attempt.score >= attempt.passing_score),
    ).where(*submitted))).one()
    extra = await db.scalar(select(func.count(TrainingExamRetry.id)).join(
        attempt, attempt.id == TrainingExamRetry.attempt_id).where(*submitted))
    maximum = plan.max_exam_attempts
    return dict(max_exam_attempts=maximum, extra_attempts=extra, attempts_used=used,
                attempts_left=max(0, maximum + extra - used) if maximum else None,
                exam_passed=bool(passed))


def attempt_result(attempt, show_questions):
    threshold = attempt.passing_score
    return dict(attempt_id=attempt.id, score=attempt.score, correct_count=attempt.correct_count,
                total_questions=attempt.total_questions, passing_score=threshold,
                passed=attempt.score >= threshold if threshold is not None else None,
                question_results=attempt.question_results if show_questions else None,
                submitted_at=attempt.submitted_at.isoformat())
