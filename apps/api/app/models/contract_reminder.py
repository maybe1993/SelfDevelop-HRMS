"""公司合同提醒设置和已发送的站内提醒。"""
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ContractReminderSetting(Base):
    __tablename__ = 'contract_reminder_setting'
    __table_args__ = (
        CheckConstraint('id = 1', name='single_setting'),
        CheckConstraint('advance_days BETWEEN 1 AND 180', name='advance_days'),
    )
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    advance_days: Mapped[int] = mapped_column(Integer, nullable=False)
    last_checked_on: Mapped[date | None] = mapped_column(Date)


class ContractReminderEvent(Base):
    __tablename__ = 'contract_reminder_event'
    contract_id: Mapped[int] = mapped_column(ForeignKey('contract.id', ondelete='CASCADE'), primary_key=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    sent_on: Mapped[date] = mapped_column(Date, nullable=False)


class ContractReminder(Base):
    __tablename__ = 'contract_reminder'
    __table_args__ = (Index('ix_contract_reminder_user', 'user_id'),)
    contract_id: Mapped[int] = mapped_column(ForeignKey('contract_reminder_event.contract_id', ondelete='CASCADE'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='CASCADE'), primary_key=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
