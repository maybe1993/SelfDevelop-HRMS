"""薪资经办逐月补齐已有外部工资的原件位置；不采纳金额、不改旧工资。"""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.responses import JSONResponse

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound, get_current_principal
from app.api.payroll_source_documents import (
    PRIVATE, READ, REGISTER, _PrivateDocumentRoute, _access, _write_login,
)
from app.core.login_access import LoginAccessError, current_login
from app.models.legacy_payroll import LegacyPayrollWageVersion
from app.services import legacy_payroll_document_links as links
from app.services import legacy_payroll_sources as sources
from app.services.field_visibility import require_visible
from app.services.payroll_document_reader import DocumentReadError
from app.services.payroll_source_documents import PayrollDocumentError


router = APIRouter(prefix='/api/v1/hr/employees', tags=['payroll'], route_class=_PrivateDocumentRoute)
PositiveId = Annotated[int, Field(strict=True, gt=0)]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
Coordinate = Annotated[str, Field(pattern=r'^[A-Z]{1,3}[1-9][0-9]{0,6}$')]
MISSING = '没有找到这位员工对应的原工资，请刷新后重新选择'
DOMAIN_ERRORS = (sources.LegacyPayrollSourceError, DocumentReadError, PayrollDocumentError)


class StrictForm(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Anchor(StrictForm):
    sheet_index: Annotated[int, Field(strict=True, ge=0, lt=256)]
    row: Annotated[int, Field(strict=True, ge=1, le=1048576)]
    employee_number_kind: Literal['original', 'system']
    employee_number_coordinate: Coordinate
    period_coordinate: Coordinate


class AmountPosition(StrictForm):
    coordinate: Coordinate
    label_coordinate: Coordinate


class AmountPositions(StrictForm):
    gross_income: AmountPosition
    net_paid: AmountPosition
    income_tax: AmountPosition
    si_employee: AmountPosition
    hf_employee: AmountPosition


class WagePosition(Anchor):
    amounts: AmountPositions


class ItemPosition(Anchor):
    item_key: str = Field(min_length=1, max_length=128)
    original_item_id: str = Field(min_length=1, max_length=128)
    identity_kind: Literal['label', 'original_item_id']
    identity_coordinate: Coordinate
    amount_coordinate: Coordinate


class Positions(StrictForm):
    wage: WagePosition
    items: list[ItemPosition] = Field(max_length=1000)


class CreateLink(StrictForm):
    wage_version_id: PositiveId
    expected_wage_digest: Digest
    document_id: UUID
    positions: Positions
    request_key: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)
    expected_previous_digest: Digest | None


def _read_permission(principal):
    for permission in ('payroll:read', READ):
        if not principal.has_permission(permission):
            raise Forbidden(permission)
    require_visible(principal, 'payroll:view_amount', 'payroll')


def _can_write(principal):
    return principal.has_permission('salary:write') and principal.has_permission(REGISTER)


def _write_permission(principal):
    _read_permission(principal)
    for permission in ('salary:write', REGISTER):
        if not principal.has_permission(permission):
            raise Forbidden(permission)


async def _final_access(request, db, principal, employee_id, *, write=False):
    if write:
        # 复用原件现有的末端flush/NOWAIT账号锁；此前来源和位置写入已全部完成。
        await _write_login(request, db, principal)
    else:
        await current_login(request, db)
    fresh = await get_current_principal(request, db)
    if fresh.user_id != principal.user_id:
        raise LoginAccessError()
    (_write_permission if write else _read_permission)(fresh)
    await (await _access(db, fresh)).employee(db, employee_id)
    await current_login(request, db)
    return fresh


def _link_view(value):
    # 不返回原字节、文件名、工作表名、原证明或其他未分类内容。
    return {key: value[key] for key in ('id', 'version', 'digest', 'previous_digest',
        'document_id', 'created_by', 'created_at', 'reason', 'integrity_verified',
        'current_for_review', 'status', 'message')} | {
            'positions': value['positions'] if value['integrity_verified'] else None}


async def _wage_view(db, record):
    base = dict(wage_id=record['wage_id'], wage_version_id=record['id'], source_version=record['version'],
        source_digest=record['digest'], period=record['period'], source_current=record['current_for_review'],
        source_system=record['original_record']['system'], original_wage_key=record['original_record']['wage_key'])
    try:
        history = await links.external_wage_document_history(db, wage_version_id=record['id'])
    except DOMAIN_ERRORS:
        return dict(**base, source_complete=False, amounts=None, income_items=[], no_annual_income=None,
            expected_previous_digest=None, can_link=False, status='NEEDS_REVIEW', links=[],
            message='这份旧工资的细项或关联记录暂不能完整核对，请联系HR补齐原资料；旧记录和原件保留。')
    snapshot = record['snapshot']
    history_rows = [_link_view(value) for value in history['versions']]
    latest = history_rows[-1] if history_rows else None
    return dict(**base, source_complete=True,
        amounts=dict(gross_income=snapshot['original_income']['gross_income'], net_paid=snapshot['original_income']['net_paid'],
            **{key: snapshot['original_tax'][key] for key in ('income_tax', 'si_employee', 'hf_employee')}),
        income_items=[{key: item[key] for key in ('item_key', 'original_item_id', 'label', 'purpose', 'amount')}
            for item in snapshot['original_income']['items']], no_annual_income=snapshot['no_annual_income'],
        expected_previous_digest=latest['digest'] if latest else None, can_link=True,
        status=latest['status'] if latest else 'UNLINKED', links=history_rows, message=history['message'])


@router.get('/{employee_id}/legacy-payroll-document-links')
async def read_links(employee_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
        year: int = Query(ge=1900, le=9998), month: int | None = Query(default=None, ge=1, le=12),
        page: int = Query(default=1, ge=1, le=10000), page_size: int = Query(default=20, ge=1, le=100)):
    _read_permission(principal)
    await (await _access(db, principal)).employee(db, employee_id)
    try:
        history = await sources.employee_history(db, employee_id, year)
        candidates = [record for record in history['wages']
            if month is None or record['period'] == f'{year:04d}-{month:02d}']
        candidates.sort(key=lambda record: (record['period'], record['wage_id'], record['version']))
        items = [await _wage_view(db, record) for record in candidates[(page - 1) * page_size:page * page_size]]
        fresh = await _final_access(request, db, principal, employee_id)
        can_link = _can_write(fresh)
        for item in items:
            item['can_link'] = bool(can_link and item['can_link'])
        return JSONResponse(dict(employee_id=employee_id, year=year, month=month, page=page, page_size=page_size,
            total=len(candidates), items=items, can_link=can_link, can_register_originals=fresh.has_permission(REGISTER),
            payroll_integration=False,
            message='请逐份选择已保管原件并核对实际位置。新增或更正关联会保留历史，不修改原工资，也不会计入发薪。'), headers=PRIVATE)
    except DOMAIN_ERRORS as exc:
        await current_login(request, db)
        raise ApiError('LEGACY_PAYROLL_DOCUMENT_REVIEW_REQUIRED', str(exc), 409) from None
    except RuntimeError:
        raise ApiError('PAYROLL_DOCUMENT_READER_UNAVAILABLE', '服务器暂时无法读取原件，请联系管理员；原件和旧记录保留。', 503) from None


@router.post('/{employee_id}/legacy-payroll-document-links', status_code=201)
async def create_link(employee_id: int, payload: CreateLink, request: Request, db: DbSession,
        principal: CurrentPrincipal, year: int = Query(ge=1900, le=9998)):
    _write_permission(principal)
    await (await _access(db, principal)).employee(db, employee_id)
    try:
        # 先取得来源写闸，再读工资/关联；不能先持共享来源闸再升级写锁。
        await sources.lock_sources(db)
        source = await db.scalar(select(LegacyPayrollWageVersion).where(
            LegacyPayrollWageVersion.id == payload.wage_version_id,
            LegacyPayrollWageVersion.employee_id == employee_id)
            .execution_options(populate_existing=True))
        if source is None or not source.period.startswith(f'{year:04d}-'):
            raise NotFound(MISSING)
        row, replay = await links.link_external_wage_document(db, wage_version_id=payload.wage_version_id,
            expected_wage_digest=payload.expected_wage_digest, document_id=payload.document_id,
            positions=payload.positions.model_dump(), actor_id=principal.user_id, request_key=payload.request_key,
            reason=payload.reason, expected_previous_digest=payload.expected_previous_digest)
        history = await links.external_wage_document_history(db, wage_version_id=source.id)
        saved = next(value for value in history['versions'] if value['id'] == row.id)
        view = _link_view(saved)
        # 真实写入/历史回读完成后再核当前账号、角色和人员范围，持账号锁到commit。
        await _final_access(request, db, principal, employee_id, write=True)
        await db.commit()
        return JSONResponse(dict(id=row.id, idempotent=replay, link=view, payroll_integration=False,
            message='原件位置已保存，旧工资和核对历史保留；尚未计入工资发放。' if not replay else
                '这次关联已经保存，本次回读原记录，没有重复新增。'), status_code=201, headers=PRIVATE)
    except DOMAIN_ERRORS as exc:
        await current_login(request, db)
        raise ApiError('LEGACY_PAYROLL_DOCUMENT_REVIEW_REQUIRED', str(exc), 409) from None
    except RuntimeError:
        raise ApiError('PAYROLL_DOCUMENT_READER_UNAVAILABLE', '服务器暂时无法读取原件，请联系管理员；原件和旧记录保留。', 503) from None
