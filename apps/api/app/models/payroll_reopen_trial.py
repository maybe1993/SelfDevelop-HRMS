"""保留逐人工资重开登记的试算草稿。"""
from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PayrollReopenTrial(Base):
    """同一登记的不同计算依据分别保存，历史草稿可追溯。"""

    __tablename__ = 'payroll_reopen_trial'
    __table_args__ = (
        UniqueConstraint('revision_id', 'id', name='uq_trial_revision_identity'),
        UniqueConstraint('revision_id', 'actor_user_id', 'request_key', name='uq_payroll_reopen_trial_actor_request'),
        CheckConstraint("calculation_ref ~ '^[0-9a-f]{64}$'", name='calculation_ref_format'),
        CheckConstraint("json_typeof(snapshot) = 'object'", name='snapshot_object'),
        CheckConstraint("btrim(request_key) <> ''", name='nonempty_request'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(
        ForeignKey('payroll_reopen_revision.id', ondelete='RESTRICT'),
    )
    calculation_ref: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON(none_as_null=True))
    actor_user_id: Mapped[int] = mapped_column()
    actor_login: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
