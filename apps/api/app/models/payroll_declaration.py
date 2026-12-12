"""每次申报导出所用的明细编号及文件指纹。不另存一份个人工资表。"""
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class PayrollDeclarationExport(Base):
    __tablename__ = 'payroll_declaration_export'
    __table_args__ = (Index('ix_declaration_actor_period', 'created_by', 'kind', 'period', 'id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    period: Mapped[str] = mapped_column(String(7))
    kind: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    operator: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(128))
    employee_count: Mapped[int]
    detail_ids: Mapped[list] = mapped_column(JSON)
    file_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
