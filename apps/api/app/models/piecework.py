"""逐人逐月计件资料；提交和他人审核分别留存，不覆盖旧版本。"""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import DateTime, ForeignKey, Integer, JSON, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class PieceworkSheet(Base):
    __tablename__ = 'payroll_piecework_sheet'
    __table_args__ = (UniqueConstraint('employee_id', 'period', name='uq_piecework_employee_period'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PieceworkVersion(Base):
    __tablename__ = 'payroll_piecework_version'
    __table_args__ = (
        UniqueConstraint('sheet_id', 'version', name='uq_piecework_sheet_version'),
        UniqueConstraint('request_key', name='uq_piecework_request'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sheet_id: Mapped[int] = mapped_column(ForeignKey('payroll_piecework_sheet.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_version_id: Mapped[int | None] = mapped_column(ForeignKey('payroll_piecework_version.id', ondelete='RESTRICT'), nullable=True)
    request_key: Mapped[str] = mapped_column(String(100), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    lines: Mapped[list] = mapped_column(JSON, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PieceworkReview(Base):
    __tablename__ = 'payroll_piecework_review'
    __table_args__ = (UniqueConstraint('version_id', name='uq_piecework_review_version'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('payroll_piecework_version.id', ondelete='RESTRICT'), nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    version_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PieceworkPrice(Base):
    __tablename__ = 'payroll_piecework_price'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project: Mapped[str] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(20))
    effective_period: Mapped[str] = mapped_column(String(7))
    employee_id: Mapped[int | None] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    department_id: Mapped[int | None] = mapped_column(ForeignKey('department.id', ondelete='RESTRICT'))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    reason: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def scope(self):
        if self.employee_id is not None:
            return 'employee'
        return 'department' if self.department_id is not None else 'company'
