"""只有负责全公司考勤的管理员可保存豁免核对草稿；没有启用、修改或删除接口。"""
from datetime import date
from fastapi import APIRouter,Request
from pydantic import BaseModel,Field,StrictInt,StrictBool,ConfigDict
from sqlalchemy import select
from app.api.deps import CurrentPrincipal,DbSession,NotFound
from app.api.auth import ApiError
from app.api.rule_versions import require_manager,_recheck_manager_write
from app.models.attendance import AttendanceExempt
from app.models.exempt_version import AttendanceExemptVersion
from app.services import exempt_versions as service

router=APIRouter(prefix='/api/v1/attendance/exempt-review-versions',tags=['exempt-review-versions'])

async def out(db,row):
    state,message=await service.state(db,row)
    try:service.verify(row);snapshot_verified=True
    except (ValueError,TypeError,KeyError,AttributeError):snapshot_verified=False
    return dict(id=row.id,source_id=row.source_id,version=row.version,snapshot=row.snapshot,employee_ids=row.employee_ids,
                effective_from=str(row.effective_from),effective_to=str(row.effective_to),digest=row.digest,
                created_by=row.created_by,created_at=row.created_at.isoformat(),state=state,message=message,
                references=row.references,attendance_policy=row.attendance_policy,
                snapshot_verified=snapshot_verified,consumer_state='review_only')

@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    return [await out(db,r) for r in (await db.scalars(select(AttendanceExemptVersion).order_by(AttendanceExemptVersion.id.desc()))).all()]

@router.get('/sources/{source_id}')
async def source(source_id:int,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    row=await db.get(AttendanceExempt,source_id,populate_existing=True)
    if row is None:raise NotFound('原设置不存在')
    value=service.snapshot(row)
    try:service.validate(value)
    except (ValueError,TypeError,KeyError) as exc:raise ApiError('EXEMPT_REVIEW_INVALID',str(exc),422) from None
    cat=await service.catalog(db)
    return dict(snapshot=value,digest=service.digest(value),catalog=cat,catalog_digest=service.digest(cat),message=service.MESSAGE)

class PolicyIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    punch_exempt:StrictBool
    leave_type_keys:list[str]
    expected_catalog_digest:str=Field(pattern='^[a-f0-9]{64}$')

class CreateIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    policy:PolicyIn | None=None
    source_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    effective_from:date
    effective_to:date

@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    try:row,replay=await service.save(db,payload.source_id,payload.expected_digest,payload.employee_ids,payload.effective_from,payload.effective_to,principal.user_id,policy=payload.policy.model_dump() if payload.policy is not None else None)
    except (ValueError,TypeError,KeyError) as exc:raise ApiError('EXEMPT_REVIEW_INVALID',str(exc),422) from None
    await _recheck_manager_write(request,db,principal)
    await db.commit()
    return dict(await out(db,row),idempotent=replay)

class PreviewIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    day_version_id:StrictInt=Field(gt=0)
    expected_day_digest:str=Field(pattern='^[a-f0-9]{64}$')
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    start_date:date
    end_date:date

@router.post('/full-preview')
async def full_preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
    from app.services.exempt_full_preview import preview
    await require_manager(db,principal)
    try:return await preview(db,**payload.model_dump())
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise ApiError('EXEMPT_PREVIEW_INVALID','全勤候选暂不能核对：'+str(exc),422) from None
