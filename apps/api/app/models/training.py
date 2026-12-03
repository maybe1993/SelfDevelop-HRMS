"""W7 培训管理 ORM 模型。

对应迁移 0008_training：
- 试卷存 question_ids 快照 + seed——生成后题库变更不影响已生成试卷
- 报名 (plan, employee) 唯一；score 仅 completed 时有值
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class TrainingCourse(Base, TimestampMixin):
    """课程（题库与计划的归属主体）。"""

    __tablename__ = "training_course"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(
        String(32), nullable=False, default="general", server_default="general"
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_hours: Mapped[Decimal] = mapped_column(
        Numeric(5, 1), nullable=False, default=Decimal("1"), server_default="1"
    )
    # W13 反馈⑬：课程信息增强（参照主流培训系统：讲师、内容大纲）
    lecturer: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="授课讲师",
    )
    content_outline: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="课程内容/大纲（章节式文本）",
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )


class TrainingPlan(Base, TimestampMixin):
    """培训计划（可包含多个课程——W13 反馈⑫：一个计划下多门课程）。"""

    __tablename__ = "training_plan"
    __table_args__ = (Index("ix_training_plan_course", "course_id"),
                      Index("ix_training_plan_reminder_date", "training_date"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 首课程（兼容旧契约；完整关系在 training_plan_course 关联表）
    course_id: Mapped[int] = mapped_column(
        ForeignKey("training_course.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    training_date: Mapped[date] = mapped_column(Date, nullable=False)
    location: Mapped[str | None] = mapped_column(String(128), nullable=True)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=50, server_default="50")
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    # W14 反馈⑩：考试允许次数（0=不限）
    passing_score: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default="60")
    show_question_results: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    max_exam_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1",
        comment="允许考试次数，0=不限",
    )


class TrainingPlanCourse(Base, TimestampMixin):
    """培训计划 × 课程 关联（W13 反馈⑫：一个计划可含多门课程）。"""

    __tablename__ = "training_plan_course"
    __table_args__ = (
        UniqueConstraint("plan_id", "course_id", name="uq_plan_course"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("training_course.id", ondelete="CASCADE"), nullable=False
    )
    sort_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class TrainingExamAttempt(Base, TimestampMixin):
    """员工考试记录（W13 反馈⑫⑬：员工端考试入口的落库载体）。

    answers 为快照提交（{question_id: answer}），交卷时后端判分：
    客观题按 answer 精确比对；得分即时回填 enrollment.score。
    """

    __tablename__ = "training_exam_attempt"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[int] = mapped_column(
        ForeignKey("exam_paper.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    answers: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    correct_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    passing_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    question_results: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TrainingExamRetry(Base):
    __tablename__ = "training_exam_retry"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attempt_id: Mapped[int] = mapped_column(ForeignKey("training_exam_attempt.id", ondelete="RESTRICT"), unique=True)
    actor_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanExamPaper(Base, TimestampMixin):
    """培训计划 × 考试试卷 关联（W13 反馈⑫：员工端考试入口依据）。

    一张计划挂一张试卷（考试唯一）；换卷即覆盖。
    """

    __tablename__ = "plan_exam_paper"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_plan_exam_paper_plan"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[int] = mapped_column(
        ForeignKey("exam_paper.id", ondelete="CASCADE"), nullable=False
    )


class TrainingEnrollment(Base, TimestampMixin):
    """报名与培训记录。"""

    __tablename__ = "training_enrollment"
    __table_args__ = (
        UniqueConstraint("plan_id", "employee_id", name="uq_enrollment_plan_emp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="enrolled", server_default="enrolled"
    )
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TrainingReservation(Base, TimestampMixin):
    """培训申请的名额记录。每次重新提交均保留上一次的结果。"""
    __tablename__ = "training_reservation"
    __table_args__ = (
        CheckConstraint("status IN ('held','released','confirmed')", name="training_reservation_status"),
        CheckConstraint("(status = 'confirmed') = (enrollment_id IS NOT NULL)", name="training_reservation_enrollment"),
        Index("uq_training_reservation_held_person", "plan_id", "employee_id", unique=True,
              postgresql_where=text("status = 'held'")),
        Index("uq_training_reservation_held_flow", "instance_id", unique=True,
              postgresql_where=text("status = 'held'")),
        Index("ix_training_reservation_flow", "instance_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instance_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("flow_instance.id", ondelete="RESTRICT"))
    plan_id: Mapped[int] = mapped_column(ForeignKey("training_plan.id", ondelete="RESTRICT"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employee.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    enrollment_id: Mapped[int | None] = mapped_column(ForeignKey("training_enrollment.id", ondelete="RESTRICT"), unique=True)


class ExamQuestion(Base, TimestampMixin):
    """题库题目。"""

    __tablename__ = "exam_question"
    __table_args__ = (Index("ix_exam_question_course", "course_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("training_course.id", ondelete="CASCADE"), nullable=True
    )
    question_type: Mapped[str] = mapped_column(String(16), nullable=False)
    stem: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str] = mapped_column(String(64), nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )


class ExamPaper(Base, TimestampMixin):
    """试卷（题目快照 + seed，可复现）。"""

    __tablename__ = "exam_paper"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("training_course.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    question_ids: Mapped[str] = mapped_column(Text, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    # W14 反馈⑧：试卷来源（manual 手动创建 / random 随机组卷），都可编辑
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="random", server_default="random",
        comment="manual手动创建/random随机组卷",
    )
