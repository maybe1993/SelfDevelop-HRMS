"""在独立库验证原件保管。样本在测试时生成，不使用公司的工资文件。"""
import asyncio
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
import pytest_asyncio
from openpyxl import Workbook
from sqlalchemy import delete, func, select

from app.models.payroll_source_document import PayrollSourceBlob, PayrollSourceDocument
from app.services.payroll_source_documents import PayrollDocumentError, original_bytes, store_original
from tests.test_hs02_sessions import accounts  # noqa: F401


@pytest_asyncio.fixture
async def custody(accounts):
    yield accounts
    async with accounts.factory() as db:
        ids = select(PayrollSourceDocument.blob_digest).where(PayrollSourceDocument.created_by == accounts.uid)
        hashes = list((await db.scalars(ids)).all())
        await db.execute(delete(PayrollSourceDocument).where(PayrollSourceDocument.created_by == accounts.uid))
        await db.execute(delete(PayrollSourceBlob).where(PayrollSourceBlob.digest.in_(hashes),
            ~PayrollSourceBlob.digest.in_(select(PayrollSourceDocument.blob_digest))))
        await db.commit()


def wages(kind):
    code = '样本' + uuid4().hex[:12]
    if kind == 'csv':
        return f'工号,应发工资\r\n{code},1200.50\r\n'.encode('utf-8-sig')
    if kind == 'xls':
        from xlwt import Workbook as LegacyWorkbook
        book = LegacyWorkbook()
        sheet = book.add_sheet('工资')
        for row, entries in enumerate([['工号', '应发工资'], [code, 1200.50]]):
            for column, value in enumerate(entries):
                sheet.write(row, column, value)
        output = BytesIO()
        book.save(output)
        return output.getvalue()
    book = Workbook()
    book.active.append(['工号', '应发工资'])
    book.active.append([code, 1200.50])
    output = BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['csv', 'xlsx', 'xls'])
async def test_payroll_original_survives_fresh_session_and_repeat(custody, kind):
    s = custody
    body = wages(kind)
    request_key = uuid4()
    name = f'十一月原工资.{kind}'
    async with s.factory() as db:
        row, replay = await store_original(db, filename=name, content=body, actor_id=s.uid, request_key=request_key)
        key = row.id
        assert not replay and row.blob_digest == sha256(body).hexdigest()
        await db.commit()
    async with s.factory() as db:
        row, replay = await store_original(db, filename=name, content=body, actor_id=s.uid, request_key=request_key)
        assert replay and row.id == key and row.original_name == name and row.file_format == kind
        assert await original_bytes(db, row) == body


@pytest.mark.asyncio
async def test_payroll_original_conflict_preserves_old_file_and_drops_unreferenced_bytes(custody):
    s = custody
    body, other, request_key = wages('csv'), wages('csv'), uuid4()
    async with s.factory() as db:
        row, _ = await store_original(db, filename='原件.csv', content=body, actor_id=s.uid, request_key=request_key)
        await db.commit()
        with pytest.raises(PayrollDocumentError):
            await store_original(db, filename='新版.csv', content=other, actor_id=s.uid, request_key=request_key)
        assert await db.get(PayrollSourceBlob, sha256(other).hexdigest()) is None
        assert await original_bytes(db, row) == body
        await db.commit()


@pytest.mark.asyncio
async def test_concurrent_repeat_stores_one_registration_and_one_original(custody):
    s = custody
    body, req = wages('csv'), uuid4()
    async def send():
        async with s.factory() as db:
            row, replay = await store_original(db, filename='原件.csv', content=body, request_key=req, actor_id=s.uid)
            await db.commit()
            return row.id, replay
    left, right = await asyncio.gather(send(), send())
    assert left[0] == right[0] and {left[1], right[1]} == {True, False}
    async with s.factory() as db:
        assert await db.scalar(select(func.count()).select_from(PayrollSourceDocument)
            .where(PayrollSourceDocument.blob_digest == sha256(body).hexdigest())) == 1


@pytest.mark.asyncio
async def test_rolling_back_upload_preserves_no_registration_or_bytes(custody):
    body = wages('csv')
    async with custody.factory() as db:
        # PostgreSQL 保存点在已有外层事务中释放后，调用方仍能整体撤回。
        row, _ = await store_original(db, filename='暂存.csv', content=body, actor_id=custody.uid, request_key=uuid4())
        key = row.id
        await db.rollback()
    async with custody.factory() as db:
        assert await db.get(PayrollSourceDocument, key) is None
        assert await db.get(PayrollSourceBlob, sha256(body).hexdigest()) is None
