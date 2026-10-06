"""W7 培训管理：课程、培训计划、报名记录、题库、试卷。

Revision ID: 0008_training
Revises: 0007_insurance
Create Date: 2026-10-06
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0008_training"
down_revision = "0007_insurance"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()

    if "training_course" not in existing:
        op.create_table(
            "training_course",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False, unique=True),
            sa.Column("name", sa.String(128), nullable=False),
            sa.Column("category", sa.String(32), nullable=False, server_default="general"),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("duration_hours", sa.Numeric(5, 1), nullable=False, server_default="1"),
            # draft / published / archived
            sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    if "training_plan" not in existing:
        op.create_table(
            "training_plan",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("course_id", sa.Integer(), sa.ForeignKey("training_course.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("title", sa.String(128), nullable=False),
            sa.Column("training_date", sa.Date(), nullable=False),
            sa.Column("location", sa.String(128), nullable=True),
            sa.Column("capacity", sa.Integer(), nullable=False, server_default="50"),
            # draft / published / closed / done
            sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_training_plan_course", "training_plan", ["course_id"])

    if "training_enrollment" not in existing:
        op.create_table(
            "training_enrollment",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            # enrolled / attended / absent / completed
            sa.Column("status", sa.String(16), nullable=False, server_default="enrolled"),
            sa.Column("score", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("plan_id", "employee_id", name="uq_enrollment_plan_emp"),
        )

    if "exam_question" not in existing:
        op.create_table(
            "exam_question",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("course_id", sa.Integer(), sa.ForeignKey("training_course.id", ondelete="CASCADE"), nullable=True),
            # single / multi / true_false
            sa.Column("question_type", sa.String(16), nullable=False),
            sa.Column("stem", sa.Text(), nullable=False),
            sa.Column("options", sa.Text(), nullable=True),  # JSON: ["A. ..","B. ..",...]
            sa.Column("answer", sa.String(64), nullable=False),
            # 1 简单 / 2 中等 / 3 困难
            sa.Column("difficulty", sa.Integer(), nullable=False, server_default="1"),
            # active / disabled
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_exam_question_course", "exam_question", ["course_id"])

    if "exam_paper" not in existing:
        op.create_table(
            "exam_paper",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("course_id", sa.Integer(), sa.ForeignKey("training_course.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(128), nullable=False),
            # 试卷快照：题目 id 列表 JSON——生成后题目变更不影响已生成试卷
            sa.Column("question_ids", sa.Text(), nullable=False),
            sa.Column("seed", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )


def downgrade() -> None:
    existing = _tables()
    for t in ("exam_paper", "exam_question", "training_enrollment",
              "training_plan", "training_course"):
        if t in existing:
            op.drop_table(t)
