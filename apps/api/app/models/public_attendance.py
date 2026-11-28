"""公出实际出勤方案；与旧单列统计用途分别保存。"""
from datetime import date
from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin


class PublicAttendanceVersion(Base, TimestampMixin):
    __tablename__ = 'public_attendance_version'
    __table_args__ = (
        CheckConstraint('end_date >= start_date', name='ck_public_attendance_dates'),
        CheckConstraint('outing_rule_id IS NOT NULL OR trip_rule_id IS NOT NULL', name='ck_public_attendance_binding'),
        CheckConstraint('(outing_rule_id IS NULL AND outing_day_id IS NULL AND outing_event_id IS NULL) OR '
                        '(outing_rule_id IS NOT NULL AND outing_day_id IS NOT NULL AND outing_event_id IS NOT NULL)',
                        name='ck_public_attendance_outing'),
        CheckConstraint('(trip_rule_id IS NULL AND trip_day_id IS NULL AND trip_event_id IS NULL) OR '
                        '(trip_rule_id IS NOT NULL AND trip_day_id IS NOT NULL AND trip_event_id IS NOT NULL)',
                        name='ck_public_attendance_trip'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    replaces_id: Mapped[int | None] = mapped_column(ForeignKey('public_attendance_version.id', ondelete='RESTRICT'))
    outing_rule_id: Mapped[int | None] = mapped_column(ForeignKey('public_outing_rule_version.id', ondelete='RESTRICT'))
    outing_day_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_day_version.id', ondelete='RESTRICT'))
    outing_event_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_day_event.id', ondelete='RESTRICT'))
    trip_rule_id: Mapped[int | None] = mapped_column(ForeignKey('public_outing_rule_version.id', ondelete='RESTRICT'))
    trip_day_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_day_version.id', ondelete='RESTRICT'))
    trip_event_id: Mapped[int | None] = mapped_column(ForeignKey('attendance_day_event.id', ondelete='RESTRICT'))
    employee_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(Integer, nullable=False)


class PublicAttendanceEvent(Base, TimestampMixin):
    __tablename__ = 'public_attendance_event'
    __table_args__ = (CheckConstraint("action IN ('enabled','stopped')", name='ck_public_attendance_action'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('public_attendance_version.id', ondelete='RESTRICT'), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    actor_id: Mapped[int] = mapped_column(Integer, nullable=False)
