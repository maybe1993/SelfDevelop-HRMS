"""一张合同申请的实际办理结果和当时的条款。"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ContractApprovalEffect(Base):
    __tablename__ = 'contract_approval_effect'
    __table_args__ = (CheckConstraint("operation IN ('sign','renew','amend','terminate')",
                                      name='contract_operation'),)

    instance_id: Mapped[int] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    source_contract_id: Mapped[int | None] = mapped_column(ForeignKey('contract.id', ondelete='RESTRICT'))
    result_contract_id: Mapped[int] = mapped_column(ForeignKey('contract.id', ondelete='RESTRICT'), nullable=False)
    source_signature: Mapped[str] = mapped_column(String(64), nullable=False)
    before_terms: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    after_terms: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ContractManualChange(Base):
    """HR 直接办理的合同变更，留存办理当时的条款。"""
    __tablename__ = 'contract_manual_change'

    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey('contract.id', ondelete='RESTRICT'), index=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    before_terms: Mapped[dict] = mapped_column(JSON, nullable=False)
    after_terms: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
