"""外出计时方案与追加启停历史；固定范围，不覆盖核对草稿。"""
from datetime import date
from sqlalchemy import Date,ForeignKey,Integer,JSON,String,CheckConstraint
from sqlalchemy.orm import Mapped,mapped_column
from app.models.base import Base,TimestampMixin

class OutingExecutionVersion(Base,TimestampMixin):
    __tablename__='outing_execution_version'
    __table_args__=(CheckConstraint('end_date >= start_date',name='ck_outing_execution_dates'),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    name:Mapped[str]=mapped_column(String(100),nullable=False)
    replaces_id:Mapped[int|None]=mapped_column(ForeignKey('outing_execution_version.id',ondelete='RESTRICT'),nullable=True)
    rule_version_id:Mapped[int]=mapped_column(ForeignKey('public_outing_rule_version.id',ondelete='RESTRICT'),nullable=False)
    day_version_id:Mapped[int]=mapped_column(ForeignKey('attendance_day_version.id',ondelete='RESTRICT'),nullable=False)
    day_event_id:Mapped[int]=mapped_column(ForeignKey('attendance_day_event.id',ondelete='RESTRICT'),nullable=False)
    employee_ids:Mapped[list]=mapped_column(JSON,nullable=False)
    start_date:Mapped[date]=mapped_column(Date,nullable=False)
    end_date:Mapped[date]=mapped_column(Date,nullable=False)
    snapshot:Mapped[dict]=mapped_column(JSON,nullable=False)
    digest:Mapped[str]=mapped_column(String(64),nullable=False)
    created_by:Mapped[int]=mapped_column(Integer,nullable=False)

class OutingExecutionEvent(Base,TimestampMixin):
    __tablename__='outing_execution_event'
    __table_args__=(CheckConstraint("action IN ('enabled','stopped')",name='ck_outing_execution_action'),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    version_id:Mapped[int]=mapped_column(ForeignKey('outing_execution_version.id',ondelete='RESTRICT'),nullable=False)
    action:Mapped[str]=mapped_column(String(16),nullable=False)
    reason:Mapped[str]=mapped_column(String(500),nullable=False)
    actor_id:Mapped[int]=mapped_column(Integer,nullable=False)
