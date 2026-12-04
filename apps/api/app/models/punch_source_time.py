"""考勤来源的时间解释版本，保存后只追加。"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PunchSourceTimeVersion(Base):
    __tablename__ = 'punch_source_time_version'
    __table_args__ = (
        CheckConstraint("time_mode IN ('employee_local', 'beijing', 'explicit_offset')",
                        name='punch_source_time_mode'),
        Index('ix_punch_source_time_source_id', 'source_system', 'id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)
    time_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
