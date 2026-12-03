"""网页上传的一份打卡文件及其暂存分段。"""
from sqlalchemy import ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PunchFile(Base, TimestampMixin):
    __tablename__ = 'punch_import_file'

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    mapping_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    scope_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    needs_company: Mapped[bool] = mapped_column(default=False, nullable=False)


class PunchFileChunk(Base):
    __tablename__ = 'punch_import_chunk'

    file_id: Mapped[str] = mapped_column(ForeignKey('punch_import_file.id', ondelete='CASCADE'), primary_key=True)
    chunk_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    rows: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
