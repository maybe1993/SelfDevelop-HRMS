"""公出实际出勤方案管理；按既有角色权限与全公司员工范围开放。"""
from datetime import date
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.api.auth import ApiError
from app.api.rule_versions import require_manager, _recheck_manager_write
from app.services import public_attendance_execution as service

router=APIRouter(prefix='/api/v1/attendance/public-attendance',tags=['public-attendance'])


class BindingIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    rule_id:StrictInt=Field(gt=0)
    expected_rule_digest:str=Field(pattern='^[a-f0-9]{64}$')
    day_id:StrictInt=Field(gt=0)
    expected_day_digest:str=Field(pattern='^[a-f0-9]{64}$')
    event_id:StrictInt=Field(gt=0)


class CreateIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=100)
    replaces_id:StrictInt|None=Field(default=None,gt=0)
    outing:BindingIn|None=None
    trip:BindingIn|None=None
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
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('PUBLIC_ATTENDANCE_INVALID',str(exc),409) from None


@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    try:row,replay=await service.save(db,**payload.model_dump(),actor=principal.user_id)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('PUBLIC_ATTENDANCE_INVALID',str(exc),422) from None
    await _recheck_manager_write(request,db,principal)
    await db.commit();_,events,latest=await service.load(db)
    return dict(await service.view(db,row,latest,events),idempotent=replay)


@router.post('/{version_id}/actions')
async def action(version_id:int,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    if not principal.has_permission('attendance:calculate'):raise Forbidden('attendance:calculate')
    try:row,event,replay=await service.action(db,version_id=version_id,**payload.model_dump(),actor=principal.user_id)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('PUBLIC_ATTENDANCE_INVALID',str(exc),409) from None
    await _recheck_manager_write(request,db,principal)
    await db.commit();_,events,latest=await service.load(db)
    return dict(await service.view(db,row,latest,events),idempotent=replay)
