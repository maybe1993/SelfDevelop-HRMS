"""Personnel files and their actual downloads, under a separate grant from contract originals."""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, String, UniqueConstraint, Uuid, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PersonnelAttachment(Base):
    __tablename__ = 'personnel_attachment'
    __table_args__ = (
        UniqueConstraint('employee_id', 'filename', 'sha256', name='uq_personnel_attachment_file'),
        CheckConstraint('size_bytes BETWEEN 1 AND 16777216 AND size_bytes = octet_length(content)',
                        name='personnel_attachment_size'),
        Index('ix_personnel_attachment_employee_created', 'employee_id', 'created_at', 'id'),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    filename: Mapped[str] = mapped_column(String(180))
    media_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    visible_to_employee: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class PersonnelAttachmentDownload(Base):
    __tablename__ = 'personnel_attachment_download'
    __table_args__ = (CheckConstraint("access_as IN ('hr', 'employee')", name='personnel_attachment_download_role'),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attachment_id: Mapped[UUID] = mapped_column(ForeignKey('personnel_attachment.id', ondelete='RESTRICT'), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    access_as: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
