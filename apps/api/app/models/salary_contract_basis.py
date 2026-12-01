"""首份月薪合同依据的历次核对，办理记录独立于原工资档案。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SalaryContractBasis(Base):
    __tablename__ = 'salary_contract_basis'
    __table_args__ = (
        UniqueConstraint('profile_id', 'version', name='uq_salary_contract_basis_profile_version'),
        CheckConstraint('version > 0', name='positive_version'),
        CheckConstraint('agreed_monthly_salary >= 0 AND profile_monthly_salary >= 0', name='nonnegative_amount'),
        CheckConstraint("(source_kind='system' AND contract_id IS NOT NULL AND contract_version IS NOT NULL AND archive_no IS NULL)"
                        " OR (source_kind='paper' AND contract_id IS NULL AND contract_version IS NULL AND archive_no IS NOT NULL)", name='source_choice'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey('salary_profile.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    source_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey('contract.id', ondelete='RESTRICT'))
    contract_version: Mapped[str | None] = mapped_column(String(64))
    contract_snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    archive_no: Mapped[str | None] = mapped_column(String(128))
    clause_location: Mapped[str | None] = mapped_column(String(240))
    agreed_monthly_salary: Mapped[Decimal] = mapped_column(Numeric(14,2), nullable=False)
    profile_monthly_salary: Mapped[Decimal] = mapped_column(Numeric(14,2), nullable=False)
    verified_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    verified_by_name: Mapped[str] = mapped_column(String(128), nullable=False)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
