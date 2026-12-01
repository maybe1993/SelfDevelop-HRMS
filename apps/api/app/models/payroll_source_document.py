"""原件字节单独保存；每次登记保留经办人和当时的文件名。"""
from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, LargeBinary, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PayrollSourceBlob(Base):
    __tablename__ = 'payroll_source_blob'
    __table_args__ = (
        CheckConstraint('byte_count > 0 AND byte_count <= 20971520 AND byte_count = octet_length(content)',
                        name='source_blob_length'),
    )
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    byte_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)


class PayrollSourceDocument(Base):
    __tablename__ = 'payroll_source_document'
    __table_args__ = (
        UniqueConstraint('created_by', 'request_key', name='uq_payroll_document_actor_request'),
        CheckConstraint("file_format IN ('xlsx', 'xls', 'csv')", name='source_document_format'),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    blob_digest: Mapped[str] = mapped_column(ForeignKey('payroll_source_blob.digest', ondelete='RESTRICT'), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(8), nullable=False)
    request_key: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
