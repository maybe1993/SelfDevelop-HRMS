"""公出规则只追加核对快照，不是计时或工资依据。"""
from datetime import date
from sqlalchemy import Date, ForeignKey, Integer, JSON, String, UniqueConstraint, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin

class PublicOutingRuleVersion(Base, TimestampMixin):
    __tablename__ = 'public_outing_rule_version'
    __table_args__ = (UniqueConstraint('source_id','version',name='uq_public_outing_source_version'),
                     CheckConstraint('version > 0 AND effective_to >= effective_from',name='ck_public_outing_version_dates'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('outing_rule.id',ondelete='RESTRICT'),nullable=False)
    version: Mapped[int] = mapped_column(Integer,nullable=False)
    effective_from: Mapped[date] = mapped_column(Date,nullable=False)
    effective_to: Mapped[date] = mapped_column(Date,nullable=False)
    employee_ids: Mapped[list] = mapped_column(JSON,nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON,nullable=False)
    digest: Mapped[str] = mapped_column(String(64),nullable=False)
    created_by: Mapped[int] = mapped_column(Integer,nullable=False)
