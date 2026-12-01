"""只有负责全公司考勤的管理员可保存公出核对草稿；没有启用、修改或删除接口。"""
from datetime import date
from typing import Literal
from fastapi import APIRouter,Request
from pydantic import BaseModel,Field,StrictInt,ConfigDict
from sqlalchemy import select
from app.api.deps import CurrentPrincipal,DbSession,NotFound
from app.api.auth import ApiError
from app.api.rule_versions import require_manager,_recheck_manager_write
from app.models.attendance import OutingRule
from app.models.public_outing_version import PublicOutingRuleVersion
from app.services import public_outing_versions as service

router=APIRouter(prefix='/api/v1/attendance/public-outing-rule-versions',tags=['public-outing-rule-versions'])

async def out(db,row):
    state,message=await service.state(db,row)
    snap=row.snapshot if isinstance(row.snapshot,dict) else {}
    try:service.verify(row);snapshot_verified=True
    except (ValueError,TypeError,KeyError,AttributeError):snapshot_verified=False
    return dict(id=row.id,source_id=row.source_id,version=row.version,snapshot=row.snapshot,employee_ids=row.employee_ids,
                effective_from=str(row.effective_from),effective_to=str(row.effective_to),digest=row.digest,
                created_by=row.created_by,created_at=row.created_at.isoformat(),state=state,message=message,
                business_type={'trip':'business_trip','outing':'outing'}.get(snap.get('kind')) if isinstance(snap.get('kind'),str) else None,
                snapshot_verified=snapshot_verified,consumer_state='review_only')

@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    return [await out(db,r) for r in (await db.scalars(select(PublicOutingRuleVersion).order_by(PublicOutingRuleVersion.id.desc()))).all()]

@router.get('/sources/{source_id}')
async def source(source_id:int,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    row=await db.get(OutingRule,source_id,populate_existing=True)
    if row is None:raise NotFound('原规则不存在')
    value=service.snapshot(row)
    try:service.validate(value)
    except (ValueError,TypeError,KeyError) as exc:raise ApiError('PUBLIC_OUTING_REVIEW_INVALID',str(exc),422) from None
    return dict(snapshot=value,digest=service.digest(value),message=service.MESSAGE)

class CreateIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    source_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    effective_from:date
    effective_to:date

@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    try:row,replay=await service.save(db,payload.source_id,payload.expected_digest,payload.employee_ids,payload.effective_from,payload.effective_to,principal.user_id)
    except (ValueError,TypeError,KeyError) as exc:raise ApiError('PUBLIC_OUTING_REVIEW_INVALID',str(exc),422) from None
    await _recheck_manager_write(request,db,principal)
    await db.commit()
    return dict(await out(db,row),idempotent=replay)

class PreviewIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    rule_version_id:StrictInt=Field(gt=0)
    expected_rule_digest:str=Field(pattern='^[a-f0-9]{64}$')
    day_version_id:StrictInt=Field(gt=0)
    expected_day_digest:str=Field(pattern='^[a-f0-9]{64}$')
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    start_date:date
    end_date:date

async def coverage_response(payload,db,principal,business_type):
    await require_manager(db,principal)
    try:return await service.preview_coverage(db,**payload.model_dump(),business_type=business_type)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('PUBLIC_OUTING_VERSION_PREVIEW_INVALID','版本预览暂无法核对：'+str(exc),422) from None

@router.post('/preview')
async def preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
    return await coverage_response(payload,db,principal,'outing')

@router.post('/trip-preview')
async def trip_preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
    return await coverage_response(payload,db,principal,'business_trip')


class MinuteTrialIn(PreviewIn):
    business_type:Literal['outing','business_trip']

@router.post('/minute-trial')
async def minute_trial(payload:MinuteTrialIn,db:DbSession,principal:CurrentPrincipal):
    from app.services.public_outing_minute_trial import preview as trial_preview
    await require_manager(db,principal)
    try:return await trial_preview(db,**payload.model_dump())
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('PUBLIC_OUTING_MINUTE_TRIAL_INVALID','公出参数试算暂无法核对：'+str(exc),422) from None
