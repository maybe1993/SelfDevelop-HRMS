"""旧年度期初逐月来源的追加核对历史；不修改原计划和工资。"""
from datetime import datetime
from sqlalchemy import (CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
                        Integer, JSON, String, Text, UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class AnnualOpeningReview(Base):
    __tablename__ = 'payroll_annual_opening_review'
    __table_args__ = (
        UniqueConstraint('employee_id', 'request_key', name='uq_annual_opening_review_request'),
        UniqueConstraint('employee_id', 'year', 'opening_digest', 'version', name='uq_annual_opening_review_version'),
        UniqueConstraint('employee_id', 'year', 'opening_digest', 'id', name='uq_annual_opening_review_identity'),
        UniqueConstraint('previous_id', name='uq_annual_opening_review_successor'),
        ForeignKeyConstraint(['employee_id', 'year', 'plan_id'],
                             ['payroll_annual_plan.employee_id', 'payroll_annual_plan.year', 'payroll_annual_plan.id'],
                             ondelete='RESTRICT', name='fk_annual_opening_review_plan_owner'),
        ForeignKeyConstraint(['employee_id', 'year', 'opening_digest', 'previous_id'],
                             ['payroll_annual_opening_review.employee_id', 'payroll_annual_opening_review.year',
                              'payroll_annual_opening_review.opening_digest', 'payroll_annual_opening_review.id'],
                             ondelete='RESTRICT', name='fk_annual_opening_review_previous_owner'),
        CheckConstraint('year BETWEEN 1900 AND 9998', name='ck_annual_opening_review_year'),
        CheckConstraint("(version = 1 AND previous_id IS NULL AND previous_digest IS NULL) OR "
                        "(version > 1 AND previous_id IS NOT NULL AND previous_digest IS NOT NULL)",
                        name='ck_annual_opening_review_chain'),
        CheckConstraint('length(request_key) > 0 AND length(reason) > 0', name='ck_annual_opening_review_text'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_id: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    opening_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
