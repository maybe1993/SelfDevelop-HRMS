"""只有全公司考勤经办人可保存公出核对草稿；没有启用、修改或删除接口。"""
from datetime import date
from fastapi import APIRouter
from pydantic import BaseModel,Field,StrictInt,ConfigDict
from sqlalchemy import select
from app.api.deps import CurrentPrincipal,DbSession,NotFound
from app.api.auth import ApiError
from app.api.rule_versions import require_manager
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
async def create(payload:CreateIn,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    try:row,replay=await service.save(db,payload.source_id,payload.expected_digest,payload.employee_ids,payload.effective_from,payload.effective_to,principal.user_id)
    except (ValueError,TypeError,KeyError) as exc:raise ApiError('PUBLIC_OUTING_REVIEW_INVALID',str(exc),422) from None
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

@router.post('/preview')
async def preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
    from datetime import timedelta
    from app.models.system import Employee
    from app.services.attendance_freshness import lock_sources
    from app.services.public_outing_preview import evaluate
    await require_manager(db,principal)
    try:
        if payload.start_date<=date.min+timedelta(days=2) or payload.end_date>=date.max-timedelta(days=2) or not 0<=(payload.end_date-payload.start_date).days<=30:
            raise ValueError('请选择不超过31天的有效日期范围')
        chosen=service.ids(payload.employee_ids)
        await lock_sources(db)
        row=await db.get(PublicOutingRuleVersion,payload.rule_version_id,populate_existing=True)
        if row is None:raise ValueError('公出核对版本不存在，请重新选择')
        service.verify(row)
        if row.digest!=payload.expected_rule_digest:raise ValueError('公出核对版本摘要不一致，请重新加载')
        if row.snapshot['kind']!='outing':raise ValueError('首批版本预览只支持外出，出差计时预览尚未接入')
        if not set(chosen)<=set(row.employee_ids) or not row.effective_from<=payload.start_date<=payload.end_date<=row.effective_to:
            raise ValueError('员工或日期超出所选核对版本范围，请重新选择，不会自动裁切')
        # 共用输入闸门后锁来源，防止检查与覆盖计算之间被另一保存替换。
        await db.scalar(select(OutingRule).where(OutingRule.id==row.source_id).with_for_update().execution_options(populate_existing=True))
        current,message=await service.state(db,row)
        if current!='review_only':raise ValueError(message)
        people={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(chosen),Employee.status.in_(['active','probation'])).order_by(Employee.id))).all()}
        if set(people)!=set(chosen):raise ValueError('员工不存在或已停用，请重新选择')
        return await evaluate(db,people,payload.start_date,payload.end_date,payload.day_version_id,payload.expected_day_digest,row.source_id,review=row)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise ApiError('PUBLIC_OUTING_VERSION_PREVIEW_INVALID','版本预览暂无法核对：'+str(exc),422) from None
