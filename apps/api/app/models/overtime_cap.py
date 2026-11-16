"""周期加班上限的明确范围版本与只追加操作记录。"""
from datetime import date
from sqlalchemy import Date, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin


class OvertimeCapVersion(Base, TimestampMixin):
    __tablename__ = 'overtime_cap_version'
    __table_args__ = (UniqueConstraint('source_id','version',name='uq_ot_cap_source_version'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('schedule_compliance.id',ondelete='RESTRICT'))
    version: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    employee_ids: Mapped[list] = mapped_column(JSON)
    snapshot: Mapped[dict] = mapped_column(JSON)
    digest: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int] = mapped_column(Integer)


class OvertimeCapEvent(Base, TimestampMixin):
    __tablename__ = 'overtime_cap_event'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('overtime_cap_version.id',ondelete='RESTRICT'))
    action: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(300))
