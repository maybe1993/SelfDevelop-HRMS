"""加班规则核对版本入口：仅全公司考勤经办人可管理，不改变计算。"""
from datetime import date
from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.attendance import OvertimeRule
from app.models.rule_version import AttendanceRuleVersion
from app.models.system import Employee
from app.services.employee_access import employee_access
from app.services import rule_versions as service

router = APIRouter(prefix='/api/v1/attendance/rule-versions', tags=['rule-versions'])


async def require_manager(db, principal):
    if not principal.has_permission('attendance:write'): raise Forbidden('attendance:write')
    if not (await employee_access(db, principal)).unrestricted:
        raise NotFound('核对版本需要全公司考勤管理范围，请联系管理员')


def out(row):
    return {'id': row.id, 'source_id': row.source_id, 'version': row.version,
            'name': row.snapshot['name'], 'code': row.snapshot['code'], 'rule_type': row.snapshot['rule_type'],
            'scope_type': row.snapshot['scope_type'], 'effective_from': row.effective_from.isoformat(),
            'effective_to': row.effective_to.isoformat(), 'digest': row.digest,
            'consumer_state': 'preview_only', 'message': service.MESSAGE}


@router.get('')
async def list_versions(db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    return [out(r) for r in (await db.execute(select(AttendanceRuleVersion).order_by(AttendanceRuleVersion.id))).scalars()]


@router.get('/sources/{source_id}')
async def source_digest(source_id: int, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    row = await db.get(OvertimeRule, source_id)
    if row is None: raise NotFound()
    return {'digest': service.digest(service.snapshot(row)), 'message': service.MESSAGE}


class VersionIn(BaseModel):
    source_id: int = Field(gt=0)
    expected_digest: str = Field(pattern='^[a-f0-9]{64}$')
    effective_from: date
    effective_to: date


@router.post('', status_code=201)
async def create_version(payload: VersionIn, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    try:
        row = await service.save_version(db, source_id=payload.source_id, expected_digest=payload.expected_digest,
            start=payload.effective_from, end=payload.effective_to, user_id=principal.user_id)
    except ValueError as e: raise NotFound(str(e)) from None
    await db.commit()
    return out(row)


class PreviewIn(BaseModel):
    employee_id: int = Field(gt=0)
    work_date: date
    rule_type: str = Field(pattern='^(workday|restday|holiday)$')


@router.post('/preview')
async def preview(payload: PreviewIn, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal)
    employee = await db.get(Employee, payload.employee_id)
    if employee is None or employee.status != 'active': raise NotFound('员工不存在或无权处理')
    rows = (await db.execute(select(AttendanceRuleVersion))).scalars().all()
    try:
        # 不从经办人的权限裁剪候选规则；损坏引用也不静默回落。
        for row in rows:
            service.validate_version(row)
            await service.validate_references(db, row.snapshot)
        chosen = service.select_version(rows, employee_id=employee.id, department_id=employee.department_id,
            position_id=employee.position_id, work_date=payload.work_date, rule_type=payload.rule_type)
    except ValueError as e: raise NotFound(str(e)) from None
    return {'selected': out(chosen) if chosen else None, 'message': service.MESSAGE,
            'basis': '按员工当前档案的直属部门与职位匹配，不包含下级部门；人员优先于职位，职位优先于部门。未还原历史任职。',
            'reason': '已找到唯一核对版本' if chosen else '没有匹配的核对版本，不自动套默认规则'}
