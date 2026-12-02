"""已签署的合同原件通过登录账号领取，每次下载都保留记录。"""
from hashlib import sha256
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import undefer
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.contract_attachment import ContractAttachment, ContractAttachmentDownload
from app.models.hr import Contract
from app.models.system import Employee
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode
from app.services.leave_proof_files import identify

MAX_BYTES = 16 * 1024 * 1024
PRIVATE = {'Cache-Control': 'private, no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'}
MISSING = '没有找到这份合同原件，或当前没有查看权限。'
READ = 'employee:contract_attachment_read'
UPLOAD = 'employee:contract_attachment_upload'
SENSITIVE_FIELDS = (
    ('employee:view_identity', 'personnel'),
    ('employee:view_contact', 'personnel'),
    ('employee:view_dates', 'personnel'),
    ('payroll:view_amount', 'payroll'),
)


class PrivateContractRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except DBAPIError:
                # 数据库存储异常可能含原件正文，不将其送进请求日志。
                raise ApiError('CONTRACT_FILE_UNAVAILABLE', '合同原件暂时无法保存或读取，请稍后重试。', 503) from None
        return guarded


router = APIRouter(prefix='/api/v1', tags=['contract-attachment'], route_class=PrivateContractRoute)


def summary(doc):
    return {'id': str(doc.id), 'filename': doc.filename, 'size_bytes': doc.size_bytes}


async def own_contract(db, principal, contract_id):
    if not principal.has_permission('portal:access') or principal.employee_id is None:
        raise Forbidden('portal:access', '请使用关联员工的账号登录员工中心。')
    row = await db.scalar(select(Contract).where(Contract.id == contract_id,
        Contract.employee_id == principal.employee_id).with_for_update(read=True))
    if row is None:
        raise NotFound(MISSING)
    return row


def attached(contract):
    return select(ContractAttachment).where(ContractAttachment.contract_id == contract.id,
                                            ContractAttachment.employee_id == contract.employee_id)


async def list_files(db, contract):
    docs = await db.scalars(attached(contract).order_by(ContractAttachment.created_at, ContractAttachment.id))
    return JSONResponse({'items': [summary(doc) for doc in docs]}, headers=PRIVATE)


async def download_file(db, principal, contract, attachment_id, access_as):
    doc = await db.scalar(attached(contract).where(ContractAttachment.id == attachment_id)
                          .options(undefer(ContractAttachment.content)))
    if doc is None:
        raise NotFound(MISSING)
    if len(doc.content) != doc.size_bytes or sha256(doc.content).hexdigest() != doc.sha256:
        raise ApiError('CONTRACT_FILE_CHANGED', '原件内容未能核对，请联系 HR。', 409)
    db.add(ContractAttachmentDownload(attachment_id=doc.id, user_id=principal.user_id, access_as=access_as))
    response = Response(doc.content, media_type=doc.media_type, headers={
        **PRIVATE, 'Content-Disposition': "attachment; filename*=UTF-8''" + quote(doc.filename, safe='')})
    await db.commit()
    return response


@router.get('/my/contracts/{contract_id}/attachments')
async def my_files(contract_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    contract = await own_contract(db, principal, contract_id)
    await current_login(request, db, lock=True)
    return await list_files(db, contract)


@router.get('/my/contracts/{contract_id}/attachments/{attachment_id}/download')
async def download_own(contract_id: int, attachment_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    contract = await own_contract(db, principal, contract_id)
    await current_login(request, db, lock=True)
    return await download_file(db, principal, contract, attachment_id, 'employee')


async def uploaded_file(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES + 16 * 1024:
            raise ApiError('CONTRACT_FILE_TOO_LARGE', '当前每份合同原件最大 16 MB。', 413)
        body.extend(chunk)

    async def receive():
        return {'type': 'http.request', 'body': bytes(body), 'more_body': False}

    try:
        async with Request(request.scope, receive).form(max_files=1, max_fields=0) as form:
            if len(form.multi_items()) != 1 or not isinstance(form.get('file'), UploadFile):
                raise ValueError('请每次选择一份合同原件。')
            file = form['file']
            content = await file.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ApiError('CONTRACT_FILE_TOO_LARGE', '当前每份合同原件最大 16 MB。', 413)
            media = identify(file.filename, content)
            return file.filename, content, media
    except ValueError as exc:
        raise ApiError('CONTRACT_FILE_INVALID', str(exc), 422) from None
    except HTTPException:
        raise ApiError('CONTRACT_FILE_INVALID', '无法读取所选文件，请重新选择。', 422) from None


async def save_file(db, principal, contract, file):
    filename, content, media = file
    digest = sha256(content).hexdigest()
    # 同一合同先取得写锁，上传过程中重复提交仍保留首次登记的内容和操作人。
    existing = await db.scalar(attached(contract).where(ContractAttachment.sha256 == digest))
    if existing is not None:
        return JSONResponse(summary(existing), headers=PRIVATE)
    doc = ContractAttachment(contract_id=contract.id, employee_id=contract.employee_id, uploaded_by=principal.user_id,
                             filename=filename, media_type=media, content=content, sha256=digest, size_bytes=len(content))
    db.add(doc)
    await db.flush()
    saved = summary(doc)
    await db.commit()
    return JSONResponse(saved, status_code=201, headers=PRIVATE)


async def managed_contract(db, request, principal, contract_id, *, writing=False):
    required = ['employee:read', READ]
    if writing:
        required.extend(['employee:write', UPLOAD])
    for code in required:
        if not principal.has_permission(code):
            raise Forbidden(code, '当前账号没有办理合同原件的权限。')
    if any(field_mode(principal, code, context) != 'visible' for code, context in SENSITIVE_FIELDS):
        raise Forbidden(READ, '查看整份合同原件需要完整查看身份证件、联系方式、个人日期和工资金额。')

    access = await employee_access(db, principal)
    contract = await db.scalar(select(Contract).where(Contract.id == contract_id,
        Contract.employee_id.in_(access.employee_ids())).with_for_update(read=not writing))
    if contract is None:
        raise NotFound(MISSING)
    await db.scalar(select(Employee.id).where(Employee.id == contract.employee_id).with_for_update(read=True))
    await current_login(request, db, lock=True)
    await (await employee_access(db, principal)).require_ids(db, [contract.employee_id], MISSING)
    return contract


@router.get('/hr/contracts/{contract_id}/attachments')
async def hr_files(contract_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    return await list_files(db, await managed_contract(db, request, principal, contract_id))


@router.post('/hr/contracts/{contract_id}/attachments', status_code=201)
async def upload_original(contract_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    # 先确认收件合同及归属，再读文件。传输结束后重新核对当前登录及人员范围。
    await managed_contract(db, request, principal, contract_id, writing=True)
    await db.rollback()
    file = await uploaded_file(request)
    contract = await managed_contract(db, request, principal, contract_id, writing=True)
    return await save_file(db, principal, contract, file)


@router.get('/hr/contracts/{contract_id}/attachments/{attachment_id}/download')
async def download_hr(contract_id: int, attachment_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    contract = await managed_contract(db, request, principal, contract_id)
    return await download_file(db, principal, contract, attachment_id, 'hr')
