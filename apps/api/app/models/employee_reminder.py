"""员工本人收到的提醒，保留发送时的内容。"""
from datetime import date, datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EmployeeReminder(Base):
    __tablename__ = 'employee_reminder'
    __table_args__ = (
        UniqueConstraint('employee_id', 'kind', 'source_key', name='uq_employee_reminder_source'),
        Index('ix_employee_reminder_inbox', 'employee_id', 'id'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='CASCADE'))
    kind: Mapped[str] = mapped_column(String(40))
    source_key: Mapped[str] = mapped_column(String(160))
    remind_on: Mapped[date]
    message: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
