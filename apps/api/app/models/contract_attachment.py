"""劳动合同已签署原件的保管和查阅记录。"""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, LargeBinary, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ContractAttachment(Base):
    __tablename__ = 'contract_attachment'
    __table_args__ = (
        UniqueConstraint('contract_id', 'sha256', name='uq_contract_attachment_content'),
        CheckConstraint('size_bytes BETWEEN 1 AND 16777216 AND size_bytes = octet_length(content)',
                        name='contract_attachment_size'),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    contract_id: Mapped[int] = mapped_column(ForeignKey('contract.id', ondelete='RESTRICT'))
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    filename: Mapped[str] = mapped_column(String(180))
    media_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class ContractAttachmentDownload(Base):
    __tablename__ = 'contract_attachment_download'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attachment_id: Mapped[UUID] = mapped_column(ForeignKey('contract_attachment.id', ondelete='RESTRICT'), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    access_as: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
