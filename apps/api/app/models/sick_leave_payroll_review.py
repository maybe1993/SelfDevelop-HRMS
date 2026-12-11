"""逐人工资草稿的病假核对历史。"""
from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SickLeavePayrollReview(Base):
    __tablename__ = 'sick_leave_payroll_review'
    __table_args__ = (
        UniqueConstraint('detail_id', 'version', name='uq_sick_leave_payroll_review_detail_version'),
        CheckConstraint('version > 0', name='positive_version'),
        CheckConstraint("quote_ref ~ '^[0-9a-f]{64}$'", name='quote_ref_format'),
        CheckConstraint("json_typeof(reviewed_days) = 'array'", name='reviewed_days_array'),
        CheckConstraint('actor_id > 0', name='positive_actor'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    detail_id: Mapped[int] = mapped_column(
        ForeignKey('payroll_detail.id', ondelete='CASCADE'),
    )
    version: Mapped[int] = mapped_column()
    quote_ref: Mapped[str] = mapped_column(String(64))
    reviewed_days: Mapped[list[dict]] = mapped_column(JSON(none_as_null=True))
    actor_id: Mapped[int] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
