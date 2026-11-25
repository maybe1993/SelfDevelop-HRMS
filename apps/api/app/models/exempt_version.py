"""考勤豁免只追加核对记录，不执行豁免或改变工资。"""
from datetime import date
from sqlalchemy import Date, Integer, JSON, String, UniqueConstraint, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin

class AttendanceExemptVersion(Base, TimestampMixin):
    __tablename__ = 'attendance_exempt_version'
    __table_args__ = (UniqueConstraint('source_id','version',name='uq_exempt_source_version'),
                     CheckConstraint('version > 0 AND effective_to >= effective_from',name='ck_exempt_version_dates'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(Integer,nullable=False)
    version: Mapped[int] = mapped_column(Integer,nullable=False)
    effective_from: Mapped[date] = mapped_column(Date,nullable=False)
    effective_to: Mapped[date] = mapped_column(Date,nullable=False)
    employee_ids: Mapped[list] = mapped_column(JSON,nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON,nullable=False)
    attendance_policy: Mapped[dict | None] = mapped_column(JSON,nullable=True)
    references: Mapped[dict] = mapped_column(JSON,nullable=False)
    digest: Mapped[str] = mapped_column(String(64),nullable=False)
    created_by: Mapped[int] = mapped_column(Integer,nullable=False)
