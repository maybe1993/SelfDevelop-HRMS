"""员工收款账号的历史版本，以及每次代发文件实际采用的明细。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, LargeBinary, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PayrollBankAccount(Base):
    __tablename__ = 'payroll_bank_account'
    __table_args__ = (Index('ix_payroll_bank_employee_version', 'employee_id', 'id'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id'))
    holder: Mapped[str] = mapped_column(String(120))
    encrypted_number: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    last_four: Mapped[str] = mapped_column(String(4))
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PayrollBankExport(Base):
    __tablename__ = 'payroll_bank_export'
    __table_args__ = (Index('ix_payroll_bank_export_task', 'task_id', 'id'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('payroll_task.id'))
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id'))
    operator_name: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class PayrollBankExportLine(Base):
    __tablename__ = 'payroll_bank_export_line'

    export_id: Mapped[int] = mapped_column(ForeignKey('payroll_bank_export.id'), primary_key=True)
    detail_id: Mapped[int] = mapped_column(ForeignKey('payroll_detail.id'), primary_key=True)
    account_version_id: Mapped[int] = mapped_column(ForeignKey('payroll_bank_account.id'))
    employee_no: Mapped[str] = mapped_column(String(32))
    net_pay: Mapped[Decimal] = mapped_column(Numeric(18, 2))
