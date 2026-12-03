from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PerformancePeriod(Base, TimestampMixin):
    __tablename__ = 'performance_period'
    __table_args__ = (
        UniqueConstraint('name', 'start_date', 'end_date'),
        CheckConstraint('end_date >= start_date', name='period_dates'),
        CheckConstraint('training BETWEEN 0 AND 100 AND completion BETWEEN 0 AND 100 AND '
                        'exams BETWEEN 0 AND 100 AND hours BETWEEN 0 AND 100 AND '
                        'completion + exams + hours = 100', name='valid_weights'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    training: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    completion: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    exams: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id'))


class PerformanceOtherScore(Base, TimestampMixin):
    __tablename__ = 'performance_other_score'
    __table_args__ = (UniqueConstraint('period_id', 'employee_id', 'version'),
                      CheckConstraint('score BETWEEN 0 AND 100 AND version > 0', name='valid_score'))
    id: Mapped[int] = mapped_column(primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey('performance_period.id'))
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id'))
    score: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    version: Mapped[int]
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id'))
