"""只追加的规则核对快照；尚未作为日报、工资或调休计算依据。"""
from datetime import date
from sqlalchemy import Date, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin


class AttendanceRuleVersion(Base, TimestampMixin):
    __tablename__ = 'attendance_rule_version'
    __table_args__ = (UniqueConstraint('source_id', 'version', name='uq_att_rule_source_version'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('overtime_rule.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date] = mapped_column(Date, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(Integer, nullable=False)


class OvertimeExecutionEvent(Base, TimestampMixin):
    """启用/暂停只追加历史；暂停后不回落到旧计算。"""
    __tablename__ = 'overtime_execution_event'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('attendance_rule_version.id', ondelete='RESTRICT'), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[int] = mapped_column(Integer, nullable=False)
