"""W7 培训管理 ORM 模型。

对应迁移 0008_training：
- 试卷存 question_ids 快照 + seed——生成后题库变更不影响已生成试卷
- 报名 (plan, employee) 唯一；score 仅 completed 时有值
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint,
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
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )


class TrainingPlan(Base, TimestampMixin):
    """培训计划（某课程的一次具体安排）。"""

    __tablename__ = "training_plan"
    __table_args__ = (Index("ix_training_plan_course", "course_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("training_course.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    training_date: Mapped[date] = mapped_column(Date, nullable=False)
    location: Mapped[str | None] = mapped_column(String(128), nullable=True)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=50, server_default="50")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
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
