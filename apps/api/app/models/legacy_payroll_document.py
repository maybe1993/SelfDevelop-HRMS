"""外部工资与已保管原件的追加关联历史，不改原工资版本。"""
from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LegacyPayrollDocumentLink(Base):
    __tablename__ = 'legacy_payroll_document_link'
    __table_args__ = (
        UniqueConstraint('wage_version_id', 'version', name='uq_lp_doc_link_version'),
        UniqueConstraint('request_key', name='uq_lp_doc_link_request'),
        UniqueConstraint('previous_id', name='uq_lp_doc_link_successor'),
        UniqueConstraint('wage_version_id', 'id', name='uq_lp_doc_link_source_owner'),
        UniqueConstraint('wage_id', 'document_digest', 'id', name='uq_lp_doc_link_wage_owner'),
        ForeignKeyConstraint(['wage_version_id', 'previous_id'],
            ['legacy_payroll_document_link.wage_version_id', 'legacy_payroll_document_link.id'],
            ondelete='RESTRICT', name='fk_lp_doc_link_previous_owner'),
        CheckConstraint('(version = 1 AND previous_id IS NULL AND previous_digest IS NULL) OR '
            '(version > 1 AND previous_id IS NOT NULL AND previous_digest IS NOT NULL)', name='ck_lp_doc_link_chain'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wage_version_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_wage_version.id', ondelete='RESTRICT'), nullable=False, index=True)
    wage_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_wage.id', ondelete='RESTRICT'), nullable=False)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[UUID] = mapped_column(ForeignKey('payroll_source_document.id', ondelete='RESTRICT'), nullable=False)
    document_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_id: Mapped[int | None] = mapped_column(ForeignKey('legacy_payroll_document_link.id', ondelete='RESTRICT'), nullable=True)
    previous_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    positions: Mapped[dict] = mapped_column(JSON, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)


class LegacyPayrollDocumentCell(Base):
    """同一文件金额格只属于一份原工资；同份工资的更正历史可继续引用。"""
    __tablename__ = 'legacy_payroll_document_cell'
    __table_args__ = (
        ForeignKeyConstraint(['wage_id', 'document_digest', 'first_link_id'],
            ['legacy_payroll_document_link.wage_id', 'legacy_payroll_document_link.document_digest', 'legacy_payroll_document_link.id'],
            ondelete='RESTRICT', name='fk_lp_doc_cell_link_owner'),
        CheckConstraint("sheet_index >= 0 AND coordinate ~ '^[A-Z]{1,3}[1-9][0-9]{0,6}$'", name='ck_lp_doc_cell_position'),
    )
    document_digest: Mapped[str] = mapped_column(ForeignKey('payroll_source_blob.digest', ondelete='RESTRICT'), primary_key=True)
    sheet_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    coordinate: Mapped[str] = mapped_column(String(12), primary_key=True)
    wage_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_wage.id', ondelete='RESTRICT'), nullable=False)
    first_link_id: Mapped[int] = mapped_column(ForeignKey('legacy_payroll_document_link.id', ondelete='RESTRICT'), nullable=False)
