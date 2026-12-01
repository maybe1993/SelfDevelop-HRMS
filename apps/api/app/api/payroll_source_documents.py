"""HR保管与查看原工资文件；不核定原工资，不改期初或已发工资。"""
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.routing import APIRoute
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.payroll_source_document import PayrollSourceDocument
from app.models.system import Employee, User
from app.services.employee_access import employee_access
from app.services.field_visibility import FieldVisibilityError, field_mode, require_visible
from app.services.payroll_document_reader import DocumentReadError, read_document_rows
from app.services.payroll_document_scope import review_document_scope
from app.services.payroll_source_documents import MAX_BYTES, PayrollDocumentError, original_bytes, original_file_format, store_original


class _PrivateDocumentRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except DBAPIError:
                # SQL异常可能含bytea绑定值，不让原文件进入通用异常日志。
                # 原异常先经过DbSession回撤；不将资料故障解释为保存成功。
                raise ApiError('PAYROLL_DOCUMENT_STORAGE_UNAVAILABLE', '原件暂时无法完成处理，请稍后重试；本次未完成登记或读取', 503) from None
        return guarded


router = APIRouter(prefix='/api/v1/payroll/source-documents', tags=['payroll'], route_class=_PrivateDocumentRoute)
REGISTER = 'payroll:document_register'
READ = 'payroll:document_read'
PRIVATE = {'Cache-Control': 'private, no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'}
MISSING = '原件不存在或无权查看'


def _permission(principal, code):
    if not principal.has_permission(code):
        raise Forbidden(code)
    require_visible(principal, 'payroll:view_amount', 'payroll')


async def _access(db, principal):
    # 正常调动不一定改变登录版本，不能沿用请求早先缓存的直属部门。
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    return await employee_access(db, principal)


async def _require_ids(db, principal, ids, *, access=None):
    access = access or await _access(db, principal)
    ordered = sorted(set(ids))
    for start in range(0, len(ordered), 500):
        await access.require_ids(db, ordered[start:start + 500], MISSING)


async def _write_login(request, db, principal):
    await db.flush()
    try:
        await db.execute(text('LOCK TABLE "app_user" IN ROW SHARE MODE NOWAIT'))
        await db.execute(select(User.id).where(User.id == principal.user_id).with_for_update(nowait=True))
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        await db.rollback()
        raise ApiError('ACCOUNT_BUSY', '账号资料正在更新，请稍后重试，本次未保存', 409) from None
    await current_login(request, db, lock=True)
    _permission(principal, REGISTER)


async def _review(db, document, content):
    try:
        result = await review_document_scope(db, filename=document.original_name, content=content)
    except (DocumentReadError, PayrollDocumentError) as exc:
        raise ApiError('PAYROLL_DOCUMENT_REVIEW_REQUIRED', str(exc), 409) from None
    except RuntimeError:
        raise ApiError('PAYROLL_DOCUMENT_READER_UNAVAILABLE', '服务器暂时不能读取原工资文件，请联系管理员；原件保留', 503) from None
    if result.get('content_sha256') != document.blob_digest:
        raise ApiError('PAYROLL_DOCUMENT_CHANGED', '原文件内容与登记记录不一致，请联系保管原件的经办人', 409)
    return result


async def _load(db, document_id):
    document = await db.get(PayrollSourceDocument, document_id, populate_existing=True)
    if document is None:
        raise NotFound(MISSING)
    try:
        content = await original_bytes(db, document)
    except PayrollDocumentError as exc:
        raise ApiError('PAYROLL_DOCUMENT_CHANGED', str(exc), 409) from None
    return document, content


def _known_ids(scope):
    return set(scope['row_employee_ids']) | set(scope['original_employee_ids'])


def _requirements_visible(principal, requirements):
    try:
        return all(field_mode(principal, item['code'], item['context']) == 'visible' for item in requirements)
    except FieldVisibilityError:
        return False


async def _view(db, principal, scope):
    access = await _access(db, principal)
    known = _known_ids(scope)
    allowed = set()
    ordered = sorted(known)
    for start in range(0, len(ordered), 500):
        allowed.update((await db.scalars(select(Employee.id).where(
            Employee.id.in_(ordered[start:start + 500]), access.predicate()))).all())
    visible = {}
    for row in scope['rows']:
        if row['kind'] != 'data' or row['employee_id'] not in allowed or not row.get('row_association_complete', False):
            continue
        needs = row.get('cell_content_requirements', {})
        coordinates = {coordinate for coordinate in row['allowed_coordinates']
            if coordinate in needs and _requirements_visible(principal, needs[coordinate])}
        if coordinates:
            visible[(row['sheet_index'], row['row'])] = (row, coordinates)
    related_sheets = {key[0] for key in visible}
    data_available = bool(visible)
    for row in scope['rows']:
        if row['kind'] != 'header' or row['sheet_index'] not in related_sheets:
            continue
        needs = row.get('cell_content_requirements', {})
        coordinates = {coordinate for coordinate in row['allowed_coordinates']
            if coordinate in needs and _requirements_visible(principal, needs[coordinate])}
        if coordinates:
            visible[(row['sheet_index'], row['row'])] = (row, coordinates)
    original_available = bool(scope['original_scope_complete']
        and set(scope['original_employee_ids']) <= allowed
        and _requirements_visible(principal, scope['original_content_requirements']))
    return dict(rows=visible, rows_available=data_available, original_available=original_available,
                known_ids=known, allowed_ids=allowed)


def _related(document, principal, view):
    # 自己登记的待核对凭据可保留；明确范围外且没有可读行时不披露。
    return view['rows_available'] or (document.created_by == principal.user_id
        and view['known_ids'] <= view['allowed_ids'])


def _receipt(document, scope, principal, view, *, idempotent=False):
    # 保管凭据不含文件名、员工、字段名、工作表名或任何原件内容。
    return dict(document_id=str(document.id), idempotent=idempotent,
        status='SCOPE_IDENTIFIED' if scope['original_scope_complete'] else 'NEEDS_REVIEW',
        message=('原件已保管，人员和内容已识别；仍需另行核对原工资，尚未计入工资。'
                 if scope['original_scope_complete'] else
                 '原件已保管，部分人员或内容还需核对；目前不能下载整份原件，也未计入工资。'),
        rows_available=bool(principal.has_permission(READ) and view['rows_available']),
        original_available=bool(principal.has_permission(READ) and view['original_available']),
        payroll_integration=False)


async def _multipart(request):
    # 先检查角色，再限量读取原始请求，避免无界multipart在鉴权前占用磁盘。
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise ApiError('PAYROLL_DOCUMENT_TOO_LARGE', '上传内容过大，请拆分后再登记，单次最多20MB', 413)
        body.extend(chunk)
    if not body:
        raise ApiError('PAYROLL_DOCUMENT_INVALID', '请选择有内容的原工资文件', 422)

    async def receive():
        return {'type': 'http.request', 'body': bytes(body), 'more_body': False}

    bounded = Request(request.scope, receive)
    try:
        async with bounded.form(max_files=1, max_fields=1) as form:
            if set(form) != {'file', 'request_key'} or any(len(form.getlist(key)) != 1 for key in form):
                raise ApiError('PAYROLL_DOCUMENT_INVALID', '请只提交原工资文件和本次登记编号，不要附加员工名单', 422)
            upload = form['file']
            if not isinstance(upload, UploadFile) or not isinstance(form['request_key'], str):
                raise ApiError('PAYROLL_DOCUMENT_INVALID', '登记内容不完整，请重新选择文件', 422)
            try:
                key = UUID(form['request_key'])
            except ValueError:
                raise ApiError('PAYROLL_DOCUMENT_INVALID', '本次登记编号无效，请重新选择文件', 422) from None
            content = await upload.read(MAX_BYTES + 1)
            if not content or len(content) > MAX_BYTES:
                raise ApiError('PAYROLL_DOCUMENT_INVALID', '请选择有内容且小于20MB的原工资文件', 422)
            return upload.filename, content, key
    except HTTPException:
        raise ApiError('PAYROLL_DOCUMENT_INVALID', '上传内容格式不正确，请重新选择文件', 422) from None


@router.post('', status_code=201)
async def register(request: Request, db: DbSession, principal: CurrentPrincipal):
    _permission(principal, REGISTER)
    filename, content, request_key = await _multipart(request)
    # 登记前核对已明确识别的人。未知内容可先保管，但不获得查看原文的许可。
    try:
        original_file_format(filename)
        scope = await review_document_scope(db, filename=filename, content=content)
    except (DocumentReadError, PayrollDocumentError) as exc:
        raise ApiError('PAYROLL_DOCUMENT_INVALID', str(exc), 422) from None
    except RuntimeError:
        raise ApiError('PAYROLL_DOCUMENT_READER_UNAVAILABLE', '服务器暂时不能读取原工资文件，请联系管理员', 503) from None
    await _require_ids(db, principal, _known_ids(scope))
    try:
        document, replay = await store_original(db, filename=filename, content=content,
            actor_id=principal.user_id, request_key=request_key)
    except PayrollDocumentError as exc:
        raise ApiError('PAYROLL_DOCUMENT_INVALID', str(exc), 409) from None
    # 唯一键/来源外键真正等待结束后再核登录、实际对应和全部已识别员工。
    await _write_login(request, db, principal)
    scope = await _review(db, document, content)
    await _require_ids(db, principal, _known_ids(scope))
    view = await _view(db, principal, scope)
    await db.commit()
    return JSONResponse(_receipt(document, scope, principal, view, idempotent=replay), status_code=201, headers=PRIVATE)


@router.get('')
async def registrations(request: Request, db: DbSession, principal: CurrentPrincipal,
                        page: int = Query(default=1, ge=1, le=10000),
                        page_size: int = Query(default=5, ge=1, le=10)):
    """本人登记的保管凭据；不列出别人的待核对原件或返回原文。"""
    _permission(principal, READ)
    documents = list((await db.scalars(select(PayrollSourceDocument).where(
        PayrollSourceDocument.created_by == principal.user_id)
        .order_by(PayrollSourceDocument.created_at.desc(), PayrollSourceDocument.id.desc())
        .offset((page - 1) * page_size).limit(page_size))).all())
    items = []
    for document in documents:
        _, content = await _load(db, document.id)
        scope = await _review(db, document, content)
        view = await _view(db, principal, scope)
        if _related(document, principal, view):
            items.append(_receipt(document, scope, principal, view))
    await current_login(request, db)
    return JSONResponse(dict(items=items, page=page,
        next_page=page + 1 if len(documents) == page_size else None), headers=PRIVATE)


@router.get('/{document_id}')
async def status(document_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    _permission(principal, READ)
    document, content = await _load(db, document_id)
    scope = await _review(db, document, content)
    await current_login(request, db)
    view = await _view(db, principal, scope)
    if not _related(document, principal, view):
        raise NotFound(MISSING)
    return JSONResponse(_receipt(document, scope, principal, view), headers=PRIVATE)


def _content_permission(principal, requirements):
    for item in requirements:
        require_visible(principal, item['code'], item['context'])


@router.get('/{document_id}/rows')
async def rows(document_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal,
               sheet_index: int = Query(ge=0), start_row: int = Query(ge=1), end_row: int = Query(ge=1)):
    _permission(principal, READ)
    if end_row < start_row or end_row - start_row >= 500:
        raise ApiError('PAYROLL_DOCUMENT_RANGE_INVALID', '请选择有效行号，一次最多查看500行', 422)
    document, content = await _load(db, document_id)
    scope = await _review(db, document, content)
    view = await _view(db, principal, scope)
    if not _related(document, principal, view):
        raise NotFound(MISSING)
    try:
        parsed = await run_in_threadpool(read_document_rows, document.original_name, content,
            sheet_index=sheet_index, start_row=start_row, end_row=end_row)
    except DocumentReadError as exc:
        raise ApiError('PAYROLL_DOCUMENT_RANGE_INVALID', str(exc), 422) from None
    result = []
    partial = False
    employee_ids = set()
    for row in parsed['rows']:
        evidence = view['rows'].get((sheet_index, row['row']))
        if not evidence:
            partial = partial or bool(row['cells'])
            continue
        checked, allowed = evidence
        cells = [{key: cell[key] for key in ('coordinate', 'kind', 'value')}
                 for cell in row['cells'] if cell['coordinate'] in allowed]
        complete = bool(checked['row_complete'] and len(cells) == len(row['cells']))
        partial = partial or not complete
        if checked['kind'] == 'data':
            employee_ids.add(checked['employee_id'])
        result.append(dict(row=row['row'], cells=cells, complete=complete))
    if not result:
        if any(row['kind'] == 'data' and row['employee_id'] is not None
               and row['employee_id'] not in view['allowed_ids'] for row in scope['rows']
               if row['sheet_index'] == sheet_index and start_row <= row['row'] <= end_row):
            raise NotFound(MISSING)
        raise ApiError('PAYROLL_DOCUMENT_REVIEW_REQUIRED', '所选行还未核对清楚或不在可查看范围，目前没有可显示的内容', 409)
    await current_login(request, db)
    await _require_ids(db, principal, employee_ids)
    return JSONResponse(dict(document_id=str(document_id), sheet_index=sheet_index,
        start_row=start_row, end_row=end_row, rows=result, partial=partial,
        message='只显示本次已核对且有权查看的内容，未显示部分不能当作空白或没有工资记录。',
        payroll_integration=False), headers=PRIVATE)


@router.get('/{document_id}/download')
async def download(document_id: UUID, request: Request, db: DbSession, principal: CurrentPrincipal):
    _permission(principal, READ)
    document, content = await _load(db, document_id)
    scope = await _review(db, document, content)
    await current_login(request, db)
    access = await _access(db, principal)
    await _require_ids(db, principal, scope['row_employee_ids'], access=access)
    if not scope['original_scope_complete']:
        raise ApiError('PAYROLL_DOCUMENT_REVIEW_REQUIRED', '整份原件仍有未核对的人员或附加内容，目前不能下载', 409)
    await _require_ids(db, principal, scope['original_employee_ids'], access=access)
    _content_permission(principal, scope['original_content_requirements'])
    return Response(content, media_type='application/octet-stream', headers={**PRIVATE,
        'Content-Disposition': f'attachment; filename="payroll-source.{document.file_format}"'})
