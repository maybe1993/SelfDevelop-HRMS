"""跨天归属具名方案、不可变版本及只追加启用历史。"""
from datetime import date
from sqlalchemy import Date,ForeignKey,Integer,JSON,String,UniqueConstraint
from sqlalchemy.orm import Mapped,mapped_column
from app.models.base import Base,TimestampMixin
class AttendanceDayPlan(Base,TimestampMixin):
 __tablename__='attendance_day_plan'
 id:Mapped[int]=mapped_column(Integer,primary_key=True)
 scenario:Mapped[str]=mapped_column(String(32),nullable=False)
 created_by:Mapped[int]=mapped_column(Integer,nullable=False)
class AttendanceDayVersion(Base,TimestampMixin):
 __tablename__='attendance_day_version'
 __table_args__=(UniqueConstraint('plan_id','version',name='uq_day_plan_version'),)
 id:Mapped[int]=mapped_column(Integer,primary_key=True)
 plan_id:Mapped[int]=mapped_column(ForeignKey('attendance_day_plan.id',ondelete='RESTRICT'),nullable=False)
 version:Mapped[int]=mapped_column(Integer,nullable=False)
 effective_from:Mapped[date]=mapped_column(Date,nullable=False)
 effective_to:Mapped[date]=mapped_column(Date,nullable=False)
 snapshot:Mapped[dict]=mapped_column(JSON,nullable=False)
 digest:Mapped[str]=mapped_column(String(64),nullable=False)
 created_by:Mapped[int]=mapped_column(Integer,nullable=False)
class AttendanceDayEvent(Base,TimestampMixin):
 __tablename__='attendance_day_event'
 id:Mapped[int]=mapped_column(Integer,primary_key=True)
 version_id:Mapped[int]=mapped_column(ForeignKey('attendance_day_version.id',ondelete='RESTRICT'),nullable=False)
 action:Mapped[str]=mapped_column(String(16),nullable=False)
 actor_id:Mapped[int]=mapped_column(Integer,nullable=False)
