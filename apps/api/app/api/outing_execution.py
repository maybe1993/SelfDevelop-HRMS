"""负责全公司考勤的管理员管理明确的外出计时方案；员工不访问管理入口。"""
from datetime import date
from typing import Literal
from fastapi import APIRouter,Request
from pydantic import BaseModel,Field,StrictInt,ConfigDict
from app.api.deps import CurrentPrincipal,DbSession,Forbidden
from app.api.auth import ApiError
from app.api.rule_versions import require_manager,_recheck_manager_write
from app.services import outing_execution as service
router=APIRouter(prefix='/api/v1/attendance/outing-execution',tags=['outing-execution'])

class CreateIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=100)
    replaces_id:StrictInt|None=Field(default=None,gt=0)
    rule_version_id:StrictInt=Field(gt=0)
    expected_rule_digest:str=Field(pattern='^[a-f0-9]{64}$')
    day_version_id:StrictInt=Field(gt=0)
    expected_day_digest:str=Field(pattern='^[a-f0-9]{64}$')
    day_event_id:StrictInt=Field(gt=0)
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    start_date:date
    end_date:date

class ActionIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    checksum:str=Field(pattern='^[a-f0-9]{64}$')
    expected_event_id:StrictInt=Field(ge=0)
    action:Literal['enabled','stopped']
    reason:str=Field(min_length=1,max_length=500)

@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    try:
        rows,events,latest=await service.load(db)
        return [await service.view(db,row,latest,events) for row in reversed(rows)]
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise ApiError('OUTING_EXECUTION_INVALID',str(exc),409) from None

@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    try:row,replay=await service.save(db,**payload.model_dump(),actor=principal.user_id)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise ApiError('OUTING_EXECUTION_INVALID',str(exc),422) from None
    await _recheck_manager_write(request,db,principal)
    await db.commit();_,events,latest=await service.load(db)
    return dict(await service.view(db,row,latest,events),idempotent=replay)

@router.post('/{version_id}/actions')
async def action(version_id:int,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    if not principal.has_permission('attendance:calculate'):raise Forbidden('attendance:calculate')
    try:row,event,replay=await service.action(db,version_id=version_id,**payload.model_dump(),actor=principal.user_id)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise ApiError('OUTING_EXECUTION_INVALID',str(exc),409) from None
    await _recheck_manager_write(request,db,principal)
    await db.commit();_,events,latest=await service.load(db)
    return dict(await service.view(db,row,latest,events),idempotent=replay)


class OverlapIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    version_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    expected_event_id:StrictInt=Field(gt=0)
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    start_date:date
    end_date:date


@router.post('/punch-overlap-preview')
async def punch_overlap(payload:OverlapIn,db:DbSession,principal:CurrentPrincipal):
    from app.services.outing_punch_overlap import preview
    await require_manager(db,principal)
    try:
        return await preview(db,**payload.model_dump())
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('OUTING_PUNCH_OVERLAP_INVALID','重叠核对暂无法完成：'+str(exc),422) from None
