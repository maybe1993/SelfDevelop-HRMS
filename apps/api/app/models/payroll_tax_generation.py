"""保存员工一个税年的各次有效累计及其过账原因。"""

from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PayrollTaxGeneration(Base):
    __tablename__ = 'payroll_tax_generation'
    __table_args__ = (
        UniqueConstraint('ledger_id', 'ledger_version', name='uq_payroll_tax_generation_version'),
        CheckConstraint('ledger_version >= 1', name='positive_version'),
        CheckConstraint("json_typeof(snapshot) = 'object'", name='snapshot_object'),
        CheckConstraint("calculation_ref ~ '^[0-9a-f]{64}$'", name='calculation_ref_format'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ledger_id: Mapped[int] = mapped_column(ForeignKey('tax_ledger.id', ondelete='RESTRICT'))
    ledger_version: Mapped[int] = mapped_column()
    cause_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey('payroll_reopen_revision.id', ondelete='RESTRICT'),
    )
    cause_detail_id: Mapped[int] = mapped_column(ForeignKey('payroll_detail.id', ondelete='RESTRICT'))
    snapshot: Mapped[dict] = mapped_column(JSON(none_as_null=True))
    calculation_ref: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
