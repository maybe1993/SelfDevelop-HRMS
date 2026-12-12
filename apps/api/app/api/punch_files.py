"""考勤管理员上传、续传及确认一份打卡文件。"""
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.api.attendance import _recheck_browser_import
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.punch_file import PunchFile, PunchFileChunk
from app.services.employee_access import employee_access
from app.services.punch_file import CHUNK_SIZE, conflict, process_file, require_file_source, scope_check
from app.services.punch_import import canonical_hash

router = APIRouter(prefix='/api/v1/attendance/import/files', tags=['attendance'])


class FileInput(BaseModel):
    client_file_id: UUID
    file_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    mapping_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    total_rows: int = Field(ge=1, le=200_000)
    source_system: str = Field(default='browser_csv', min_length=1, max_length=32)


class FileRow(BaseModel):
    row_number: int = Field(ge=1)
    record: dict[str, str | int | None]


class ChunkInput(BaseModel):
    rows: list[FileRow] = Field(min_length=1, max_length=CHUNK_SIZE)


def authorized(principal):
    if not principal.has_permission('attendance:import'):
        raise Forbidden('attendance:import')


async def owned(db, principal, file_id, *, lock=False):
    authorized(principal)
    query = select(PunchFile).where(PunchFile.id == str(file_id), PunchFile.owner_id == principal.user_id)
    if lock:
        query = query.with_for_update()
    file = await db.scalar(query)
    if file is None:
        raise NotFound('没有找到这份文件，请使用原上传账号')
    if file.state != 'uploading':
        await scope_check(db, await employee_access(db, principal), file.scope_ids, file.needs_company)
    return file


async def receipt(db, file):
    chunks = (await db.scalars(select(PunchFileChunk.chunk_no).where(
        PunchFileChunk.file_id == file.id).order_by(PunchFileChunk.chunk_no))).all()
    return dict(client_file_id=file.id, state=file.state, total_rows=file.total_rows,
                chunk_size=CHUNK_SIZE, received_chunks=list(chunks),
                report={key: value for key, value in file.report.items() if not key.startswith('_')} if file.report else None)


async def checked_receipt(request, db, principal, file):
    """取齐回执后再确认登录和人员范围，包含已完成文件的再次确认。"""
    await db.flush()  # 本次刚收到的文件分段也要出现在回执中。
    result = await receipt(db, file)
    await _recheck_browser_import(request, db, principal, [])
    if file.state != 'uploading':
        await scope_check(db, await employee_access(db, principal), file.scope_ids, file.needs_company)
    return result


@router.post('')
async def open_file(payload: FileInput, request: Request, db: DbSession, principal: CurrentPrincipal):
    authorized(principal)
    fields = payload.model_dump(exclude={'client_file_id'})
    prior = await db.scalar(select(PunchFile).where(PunchFile.id == str(payload.client_file_id),
        PunchFile.owner_id == principal.user_id, PunchFile.state == 'completed').with_for_update())
    if prior is not None:
        if any(getattr(prior, key) != value for key, value in fields.items()):
            raise conflict('此编号对应另一份文件或列对应关系，请重新选择文件')
        result = await checked_receipt(request, db, principal, prior)
        await db.commit()
        return result
    await require_file_source(db, payload.source_system)
    # 清除一周无人继续办理的暂存文件。已保存的批次永久保留回执。
    expired = select(PunchFile.id).where(
        PunchFile.state != 'completed', PunchFile.updated_at < func.now() - timedelta(days=7)
    ).order_by(PunchFile.updated_at).limit(10).with_for_update(skip_locked=True)
    await db.execute(delete(PunchFile).where(PunchFile.id.in_(expired)))
    await db.execute(insert(PunchFile).values(id=str(payload.client_file_id), owner_id=principal.user_id,
        state='uploading', **fields).on_conflict_do_nothing(index_elements=[PunchFile.id]))
    file = await owned(db, principal, payload.client_file_id, lock=True)
    if any(getattr(file, key) != value for key, value in fields.items()):
        raise conflict('此编号对应另一份文件或列对应关系，请重新选择文件')
    result = await checked_receipt(request, db, principal, file)
    await db.commit()
    return result


@router.get('/{file_id}')
async def read_file(file_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    return await checked_receipt(request, db, principal, await owned(db, principal, file_id))


@router.put('/{file_id}/chunks/{chunk_no}')
async def put_chunk(file_id: UUID, chunk_no: int, payload: ChunkInput, request: Request,
                    db: DbSession, principal: CurrentPrincipal):
    file = await owned(db, principal, file_id, lock=True)
    if file.state != 'completed':
        await require_file_source(db, file.source_system)
    expected = min(CHUNK_SIZE, file.total_rows - (chunk_no - 1) * CHUNK_SIZE)
    if chunk_no < 1 or len(payload.rows) != expected:
        raise conflict('本段行数与整份文件不符，请重新选择原文件')
    rows = [item.model_dump() for item in payload.rows]
    numbers = [item.row_number for item in payload.rows]
    if numbers != sorted(set(numbers)):
        raise conflict('本段原行号重复或顺序有误，请重新选择原文件')
    digest = canonical_hash(rows)
    prior = await db.get(PunchFileChunk, (file.id, chunk_no))
    if prior:
        if prior.digest != digest:
            raise conflict('该段已上传，重传内容不同，请重新选择原文件')
    elif file.state != 'uploading':
        raise conflict('这份文件已经完成预查，不能再改变内容')
    else:
        db.add(PunchFileChunk(file_id=file.id, chunk_no=chunk_no, digest=digest, rows=rows))
        file.updated_at = func.now()
    result = await checked_receipt(request, db, principal, file)
    await db.commit()
    return result


async def process(request, db, principal, file_id, *, save):
    file = await owned(db, principal, file_id, lock=True)
    if save and file.state == 'uploading':
        raise conflict('请先完成整份文件的预查，再确认导入')
    if file.state != 'completed':
        try:
            await process_file(request, db, principal, file, save=save)
            result = await receipt(db, file)
            await db.commit()
            return result
        except IntegrityError:
            await db.rollback()
            raise conflict('保存遇到冲突，整份文件未保存，请重新核对') from None
    return await checked_receipt(request, db, principal, file)


@router.post('/{file_id}/precheck')
async def precheck_file(file_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    return await process(request, db, principal, file_id, save=False)


@router.post('/{file_id}/confirm')
async def confirm_file(file_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    return await process(request, db, principal, file_id, save=True)
