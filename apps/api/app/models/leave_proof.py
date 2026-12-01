"""请假证明只保存原件，换件时保留以前的归属和查阅记录。"""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LeaveProof(Base):
    __tablename__ = 'leave_proof'
    __table_args__ = (
        CheckConstraint('size_bytes > 0 AND size_bytes <= 5242880 AND size_bytes = octet_length(content)', name='leave_proof_size'),
        CheckConstraint('num_nonnulls(instance_id, leave_record_id) <= 1', name='leave_proof_one_target'),
        CheckConstraint('active OR num_nonnulls(instance_id, leave_record_id) = 1', name='leave_proof_history_target'),
        Index('uq_leave_proof_current_instance', 'instance_id', unique=True, postgresql_where=text('active AND instance_id IS NOT NULL')),
        Index('uq_leave_proof_current_record', 'leave_record_id', unique=True, postgresql_where=text('active AND leave_record_id IS NOT NULL')),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    filename: Mapped[str] = mapped_column(String(180))
    media_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    instance_id: Mapped[int | None] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'))
    leave_record_id: Mapped[int | None] = mapped_column(ForeignKey('leave_record.id', ondelete='RESTRICT'))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text('true'), default=True)


class LeaveProofDownload(Base):
    __tablename__ = 'leave_proof_download'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    proof_id: Mapped[UUID] = mapped_column(ForeignKey('leave_proof.id', ondelete='RESTRICT'), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'))
    access_as: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
