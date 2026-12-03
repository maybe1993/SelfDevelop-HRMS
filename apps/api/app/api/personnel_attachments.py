"""Store personnel files privately. Owners only see files individually shared with them."""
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
from app.models.personnel_attachment import PersonnelAttachment, PersonnelAttachmentDownload
from app.models.system import Employee
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode
from app.services.leave_proof_files import identify

MAX_BYTES = 16 * 1024 * 1024
PRIVATE = {'Cache-Control': 'private, no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'}
MISSING = '没有找到这份档案附件，或当前没有查看权限。'
READ = 'employee:personnel_attachment_read'
UPLOAD = 'employee:personnel_attachment_upload'
SENSITIVE_FIELDS = ('employee:view_identity','employee:view_contact','employee:view_dates','employee:view_other_sensitive')


class PrivatePersonnelFileRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except DBAPIError:
                # SQL 绑定参数可能包含文件正文和原名，避免进入外层异常日志。
                raise ApiError('PERSONNEL_FILE_UNAVAILABLE', '档案附件暂时无法保存或读取，请稍后重试。', 503) from None
        return guarded


router = APIRouter(prefix='/api/v1', tags=['personnel-attachments'], route_class=PrivatePersonnelFileRoute)


def summary(doc, *, own=False):
    result = {'id': str(doc.id), 'filename': doc.filename, 'size_bytes': doc.size_bytes}
    if not own:
        result['visible_to_employee'] = doc.visible_to_employee
    return result


async def own_employee(db, request, principal):
    if not principal.has_permission('portal:access') or principal.employee_id is None:
        raise Forbidden('portal:access', '请使用关联员工的账号登录员工中心。')
    employee_id = await db.scalar(select(Employee.id).where(Employee.id == principal.employee_id).with_for_update(read=True))
    _, user = await current_login(request, db, lock=True)
    if employee_id is None or user.id != principal.user_id or user.employee_id != employee_id:
        raise NotFound(MISSING)
    return employee_id


async def managed_employee(db, request, principal, employee_id, *, writing=False):
    codes = ['employee:read', READ] + (['employee:write', UPLOAD] if writing else [])
    for code in codes:
        if not principal.has_permission(code):
            raise Forbidden(code, '当前账号没有办理人事档案附件的权限。')
    if any(field_mode(principal, code, 'personnel') != 'visible' for code in SENSITIVE_FIELDS):
        raise Forbidden(READ, '查看整份档案附件需要完整查看身份证件、联系方式、个人日期及其他敏感人员资料。')
    access = await employee_access(db, principal)
    target = await db.scalar(select(Employee.id).where(Employee.id == employee_id, access.predicate())
                             .with_for_update(read=not writing))
    if target is None:
        raise NotFound(MISSING)
    _, user = await current_login(request, db, lock=True)
    if user.id != principal.user_id:
        raise NotFound(MISSING)
    await (await employee_access(db, principal)).require_ids(db, [employee_id], MISSING)
    return employee_id


def files_for(employee_id, *, own=False):
    query = select(PersonnelAttachment).where(PersonnelAttachment.employee_id == employee_id)
    return query.where(PersonnelAttachment.visible_to_employee.is_(True)) if own else query


async def list_files(db, employee_id, *, own=False):
    docs = await db.scalars(files_for(employee_id, own=own).order_by(PersonnelAttachment.created_at, PersonnelAttachment.id))
    return JSONResponse({'items':[summary(doc, own=own) for doc in docs]}, headers=PRIVATE)


async def download_file(db, principal, employee_id, attachment_id, *, own=False):
    doc = await db.scalar(files_for(employee_id, own=own).where(PersonnelAttachment.id == attachment_id)
                          .options(undefer(PersonnelAttachment.content)))
    if doc is None:
        raise NotFound(MISSING)
    if len(doc.content) != doc.size_bytes or sha256(doc.content).hexdigest() != doc.sha256:
        raise ApiError('PERSONNEL_FILE_CHANGED', '附件内容未能核对，请联系 HR。', 409)
    db.add(PersonnelAttachmentDownload(attachment_id=doc.id, user_id=principal.user_id,
                                       access_as='employee' if own else 'hr'))
    response = Response(doc.content, media_type=doc.media_type, headers={
        **PRIVATE, 'Content-Disposition': "attachment; filename*=UTF-8''" + quote(doc.filename, safe='')})
    await db.commit()
    return response


async def uploaded_file(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES + 16 * 1024:
            raise ApiError('PERSONNEL_FILE_TOO_LARGE', '当前每份档案附件最大 16 MB。', 413)
        body.extend(chunk)

    async def receive():
        return {'type': 'http.request', 'body': bytes(body), 'more_body': False}

    try:
        async with Request(request.scope, receive).form(max_files=1, max_fields=1) as form:
            file = form.get('file')
            visibility = form.get('visible_to_employee', 'false')
            if not isinstance(file, UploadFile) or set(form) - {'file','visible_to_employee'}:
                raise ValueError('请每次选择一份人事档案附件。')
            if not isinstance(visibility, str) or visibility not in ('true', 'false'):
                raise ValueError('请选择是否让员工本人查看这份附件。')
            content = await file.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ApiError('PERSONNEL_FILE_TOO_LARGE', '当前每份档案附件最大 16 MB。', 413)
            return file.filename, content, identify(file.filename, content), visibility == 'true'
    except ValueError as exc:
        raise ApiError('PERSONNEL_FILE_INVALID', str(exc), 422) from None
    except HTTPException:
        raise ApiError('PERSONNEL_FILE_INVALID', '无法读取所选文件，请重新选择。', 422) from None


@router.get('/my/personnel-attachments')
async def my_files(request: Request, db: DbSession, principal: CurrentPrincipal):
    employee_id = await own_employee(db, request, principal)
    return await list_files(db, employee_id, own=True)


@router.get('/my/personnel-attachments/{attachment_id}/download')
async def download_own(attachment_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    employee_id = await own_employee(db, request, principal)
    return await download_file(db, principal, employee_id, attachment_id, own=True)


@router.get('/hr/employees/{employee_id}/attachments')
async def hr_files(employee_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    await managed_employee(db, request, principal, employee_id)
    return await list_files(db, employee_id)


@router.post('/hr/employees/{employee_id}/attachments', status_code=201)
async def upload_attachment(employee_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    await managed_employee(db, request, principal, employee_id, writing=True)
    await db.rollback()
    filename, content, media, visible = await uploaded_file(request)
    # 对象行锁使同一员工的重复上传能读取已经存在的记录并保持首次可见性。
    await managed_employee(db, request, principal, employee_id, writing=True)
    digest = sha256(content).hexdigest()
    existing = await db.scalar(files_for(employee_id).where(PersonnelAttachment.filename == filename,
                                                            PersonnelAttachment.sha256 == digest))
    if existing is not None:
        if existing.visible_to_employee != visible:
            raise ApiError('PERSONNEL_FILE_ALREADY_SAVED', '这份附件已保存，可见范围沿用原登记。', 409)
        return JSONResponse(summary(existing), headers=PRIVATE)
    doc = PersonnelAttachment(employee_id=employee_id, uploaded_by=principal.user_id, filename=filename, media_type=media,
                              content=content, sha256=digest, size_bytes=len(content), visible_to_employee=visible)
    db.add(doc)
    await db.flush()
    result = summary(doc)
    await db.commit()
    return JSONResponse(result, status_code=201, headers=PRIVATE)


@router.get('/hr/employees/{employee_id}/attachments/{attachment_id}/download')
async def download_hr(employee_id: int, attachment_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    await managed_employee(db, request, principal, employee_id)
    return await download_file(db, principal, employee_id, attachment_id)
