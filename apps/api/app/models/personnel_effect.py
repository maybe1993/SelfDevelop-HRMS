"""已批准人事安排；保留取消和核对状态，不覆盖原审批。"""
from datetime import date, datetime
from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin


class PersonnelApprovalEffect(Base, TimestampMixin):
    __tablename__ = 'personnel_approval_effect'
    __table_args__ = (
        CheckConstraint("business_type IN ('regular','transfer','resign')", name='personnel_effect_kind'),
        CheckConstraint("status IN ('pending','applied','needs_review','cancelled')", name='personnel_effect_status'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instance_id: Mapped[int] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'), unique=True, nullable=False)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), index=True, nullable=False)
    business_type: Mapped[str] = mapped_column(String(24), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    target_department_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_position_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    applied_event_id: Mapped[int | None] = mapped_column(ForeignKey('lifecycle_event.id', ondelete='RESTRICT'), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
