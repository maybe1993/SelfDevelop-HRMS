"""员工及获授权的 HR 上传请假证明。原件只经当前角色核对后下载。"""
from hashlib import sha256
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.leave_proof import LeaveProof, LeaveProofDownload
from app.models.system import Employee
from app.services.employee_access import employee_access
from app.services.leave_proof_files import MAX_BYTES, identify
from app.services.leave_proofs import READ, LeaveProofError, for_download, receipt, verify_download_scope

PRIVATE = {'Cache-Control': 'private, no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'}


class PrivateProofRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except DBAPIError:
                # 数据库异常有时含文件原文，不能进入通用业务日志。
                raise ApiError('LEAVE_PROOF_STORAGE_UNAVAILABLE', '证明暂时无法保存或读取，请稍后重试', 503) from None
        return guarded


router = APIRouter(prefix='/api/v1/leave-proofs', tags=['leave-proof'], route_class=PrivateProofRoute)


async def _upload_data(request):
    limit = MAX_BYTES + 16 * 1024
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > limit:
            raise ApiError('LEAVE_PROOF_TOO_LARGE', '每份证明最多 5 MB，请缩小文件后重试', 413)
        data.extend(part)

    async def receive():
        return {'type': 'http.request', 'body': bytes(data), 'more_body': False}

    try:
        async with Request(request.scope, receive).form(max_files=1, max_fields=1) as form:
            if set(form) not in ({'file'}, {'file', 'employee_id'}) or any(len(form.getlist(k)) != 1 for k in form):
                raise LeaveProofError('每次请选择一份证明，代录时请选择对应员工')
            upload = form['file']
            if not isinstance(upload, UploadFile):
                raise LeaveProofError('请先选择要上传的证明')
            employee = form.get('employee_id')
            if employee is not None and (not isinstance(employee, str) or not employee.isascii()
                    or not employee.isdecimal() or len(employee) > 10 or not 0 < int(employee) <= 2147483647):
                raise LeaveProofError('请选择有效的请假员工')
            content = await upload.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ApiError('LEAVE_PROOF_TOO_LARGE', '每份证明最多 5 MB，请缩小文件后重试', 413)
            return upload.filename, content, int(employee) if employee is not None else None
    except HTTPException:
        raise LeaveProofError('上传内容格式不正确，请重新选择一份文件') from None


@router.post('', status_code=201)
async def upload_proof(request: Request, db: DbSession, principal: CurrentPrincipal):
    can_self = principal.has_permission('portal:access') and principal.employee_id is not None
    can_hr = principal.has_permission(READ) and principal.has_permission('leave:write')
    if not (can_self or can_hr):
        raise Forbidden(READ, '当前账号不能上传请假证明')
    try:
        filename, content, explicit_employee = await _upload_data(request)
        media = identify(filename, content)
    except LeaveProofError as exc:
        raise ApiError('LEAVE_PROOF_INVALID', str(exc), 422) from None
    if explicit_employee is not None and not can_hr:
        raise Forbidden(READ, '只有获授权的人事可以替所负责的员工上传请假证明')
    if explicit_employee is None and not can_self:
        raise ApiError('LEAVE_PROOF_EMPLOYEE_REQUIRED', '代录证明时请选择请假员工', 422)
    employee_id = explicit_employee if explicit_employee is not None else principal.employee_id
    await current_login(request, db, lock=True)
    employee = await db.scalar(select(Employee).where(Employee.id == employee_id).with_for_update(read=True))
    if employee is None:
        raise NotFound('员工不存在或无权访问')
    if explicit_employee is not None:
        await (await employee_access(db, principal)).require_ids(db, [employee_id])
    doc = LeaveProof(employee_id=employee_id, uploaded_by=principal.user_id, filename=filename, content=content,
                     size_bytes=len(content), media_type=media, sha256=sha256(content).hexdigest())
    db.add(doc)
    await db.flush()
    result = receipt(doc)
    await db.commit()
    return JSONResponse(result, status_code=201, headers=PRIVATE)


@router.get('/{proof_id}/download')
async def download_proof(proof_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    try:
        doc, reason, content = await for_download(db, principal, proof_id)
    except LeaveProofError as exc:
        raise ApiError('LEAVE_PROOF_CHANGED', str(exc), 409) from None
    await current_login(request, db, lock=True)
    reason = await verify_download_scope(db, principal, doc, reason)
    db.add(LeaveProofDownload(proof_id=doc.id, user_id=principal.user_id, access_as=reason))
    headers = dict(PRIVATE, **{'Content-Disposition': "attachment; filename*=UTF-8''" + quote(doc.filename, safe='')})
    result = Response(content, media_type=doc.media_type, headers=headers)
    await db.commit()
    return result
