"""保管上传的原文件。原件登记与工资核定是两项独立操作。"""
import hashlib
from pathlib import PurePath
from uuid import UUID, uuid4

from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.payroll_source_document import PayrollSourceBlob, PayrollSourceDocument

# 与服务器入口现有的20 MiB请求上限一致；接收端还应在读取时限制字节数。
MAX_BYTES = 20 * 1024 * 1024


class PayrollDocumentError(ValueError):
    pass


def original_file_format(name: str) -> str:
    if (not isinstance(name, str) or not name.strip() or len(name) > 255
            or any(ord(c) < 32 or ord(c) == 127 for c in name) or '/' in name or '\\' in name):
        raise PayrollDocumentError('请使用原工资表的文件名，不要填写文件夹路径。')
    suffix = PurePath(name).suffix.lower().lstrip('.')
    if suffix not in ('xlsx', 'xls', 'csv'):
        raise PayrollDocumentError('请选择 Excel 工资表（.xlsx 或 .xls）或 CSV 工资表。')
    return suffix


async def original_bytes(db, document: PayrollSourceDocument) -> bytes:
    row = (await db.execute(select(PayrollSourceBlob.byte_count, PayrollSourceBlob.content)
        .where(PayrollSourceBlob.digest == document.blob_digest))).one_or_none()
    if row is None or len(row.content) != row.byte_count or hashlib.sha256(row.content).hexdigest() != document.blob_digest:
        raise PayrollDocumentError('原工资文件缺失或内容与登记时不一致，请联系负责保管原件的经办人。')
    return row.content


async def store_original(db, *, filename: str, content: bytes, actor_id: int, request_key: UUID):
    """调用方先核对上传权限，持有事务到最后一次角色复核，负责提交或回滚。"""
    kind = original_file_format(filename)
    if not isinstance(content, bytes) or not content or len(content) > MAX_BYTES:
        raise PayrollDocumentError('请选择有内容且不超过 20 MiB 的原工资文件。')
    if not isinstance(request_key, UUID):
        raise PayrollDocumentError('本次上传信息不完整，请重新选择文件上传。')
    from app.services.payroll_document_reader import DocumentReadError, inspect_document
    try:
        inspection = await run_in_threadpool(inspect_document, filename, content)
    except DocumentReadError as exc:
        raise PayrollDocumentError(str(exc)) from None
    if inspection['format'] != kind:
        raise PayrollDocumentError('文件内容与扩展名不一致，请重新选择原工资表。')
    digest = hashlib.sha256(content).hexdigest()

    # 同一份文件只存一份字节。并行提交由数据库唯一键排队。
    async with db.begin_nested():
        await db.execute(insert(PayrollSourceBlob).values(digest=digest, content=content, byte_count=len(content))
            .on_conflict_do_nothing(index_elements=[PayrollSourceBlob.digest]))
        inserted = await db.scalar(insert(PayrollSourceDocument).values(id=uuid4(), blob_digest=digest,
            original_name=filename, file_format=kind, request_key=request_key, created_by=actor_id)
            .on_conflict_do_nothing(index_elements=[PayrollSourceDocument.created_by, PayrollSourceDocument.request_key])
            .returning(PayrollSourceDocument.id))
        document = (await db.scalars(select(PayrollSourceDocument).where(
            PayrollSourceDocument.created_by == actor_id, PayrollSourceDocument.request_key == request_key
        ).execution_options(populate_existing=True))).one()
        if (document.blob_digest, document.original_name, document.file_format) != (digest, filename, kind):
            raise PayrollDocumentError('这次上传已登记过另一份文件，请重新选择文件。')
        # 同一摘要复用时也核对实际字节，不能只靠登记过的文件编号采用。
        if await original_bytes(db, document) != content:
            raise PayrollDocumentError('上传的文件与已有原件内容不一致，请重新核对。')
        return document, inserted is None
