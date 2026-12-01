"""考勤设置下的跨天归属统一入口；配置能力与实际消费者分别说明。"""
from datetime import date
from fastapi import APIRouter,Request
from pydantic import BaseModel,Field,StrictInt
from app.api.deps import CurrentPrincipal,DbSession,Forbidden,NotFound
from app.api.rule_versions import require_manager,_recheck_manager_write
from app.services import day_policies as service,day_policy_rules as rules
router=APIRouter(prefix='/api/v1/attendance/settings/day-policies',tags=['day-policies'])

def out(row,event=None):
 supported=True
 try:rules.supported(row.snapshot)
 except ValueError:supported=False
 return {'id':row.id,'plan_id':row.plan_id,'version':row.version,'effective_from':str(row.effective_from),'effective_to':str(row.effective_to),'snapshot':row.snapshot,'digest':row.digest,'consumer_supported':supported,'state':event.action if event else 'preview_only','event_id':event.id if event else 0}

@router.get('/catalog')
async def catalog(db:DbSession,principal:CurrentPrincipal):
 if not (principal.has_permission('attendance:read') or principal.has_permission('portal:access')):raise Forbidden('attendance:read')
 from app.services.employee_access import employee_access
 manage=principal.has_permission('attendance:write') and (await employee_access(db,principal)).unrestricted
 return {'can_manage':manage,'can_publish':manage and principal.has_permission('attendance:calculate'),'scenes':rules.catalog(),'defaults':rules.DEFAULTS,'message':'同场景按人员、职位、直属部门、明确公司默认的顺序选择；同级冲突暂停，不自动覆盖。仅明确支持并另行确认的版本参与主动重算。'}

@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal);versions,events=await service.load(db);latest={e.version_id:e for e in events}
 try:
  for row in versions:rules.verify(row)
 except (ValueError,TypeError,KeyError):raise NotFound('归属方案资料无法核对，请联系管理员') from None
 result=[]
 for row in sorted(versions,key=lambda r:r.id,reverse=True):
  successors=[v for v in versions if v.plan_id==row.plan_id and v.version>row.version and v.id in latest]
  replacement=min((v.effective_from for v in successors),default=None)
  result.append(dict(out(row,latest.get(row.id)),replacement_from=str(replacement) if replacement else None))
 return result

class SaveIn(BaseModel):
 model_config={'extra':'forbid'}
 plan_id:StrictInt|None=Field(default=None,gt=0)
 name:str=Field(min_length=1,max_length=64)
 scenario:str
 scope_type:str
 scope_values:list[StrictInt]
 method:str
 timezone:str='Asia/Shanghai'
 claim_mode:str='provided_work_date'
 day_type_basis:str='attribution_day'
 round_basis:str='per_day'
 period_basis:str='attribution_day'
 conflict_action:str='block'
 boundary_time:str='00:00'
 effective_from:date
 effective_to:date

@router.post('',status_code=201)
async def save(payload:SaveIn,request:Request,db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal)
 value=payload.model_dump(exclude={'plan_id','effective_from','effective_to'})
 try:row=await service.save(db,plan_id=payload.plan_id,value=value,start=payload.effective_from,end=payload.effective_to,actor=principal.user_id)
 except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc)) from None
 await _recheck_manager_write(request,db,principal)
 await db.commit();return out(row)

class ActionIn(BaseModel):
 model_config={'extra':'forbid'}
 expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
 expected_event_id:StrictInt=Field(ge=0)

@router.post('/{version_id}/{kind}')
async def action(version_id:int,kind:str,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal)
 if not principal.has_permission('attendance:calculate'):raise Forbidden('attendance:calculate')
 try:row,event,repeated=await service.action(db,version_id=version_id,kind=kind,checksum=payload.expected_digest,expected=payload.expected_event_id,actor=principal.user_id)
 except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc)) from None
 await _recheck_manager_write(request,db,principal)
 await db.commit();return dict(out(row,event),idempotent=repeated)


class PreviewIn(BaseModel):
 employee_id:StrictInt=Field(gt=0)
 work_date:date
 scenario:str='overtime_approval'

@router.post('/preview')
async def preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal)
 if payload.scenario not in rules.SCENES:raise NotFound('请选择有效的业务场景')
 from app.models.system import Employee
 employee=await db.get(Employee,payload.employee_id)
 if employee is None:raise NotFound('员工不存在或无权处理')
 try:
  chosen=rules.choose(await service.active(db),employee,payload.work_date,payload.scenario)
  if chosen:await service.references(db,chosen[0].snapshot)
 except (ValueError,TypeError,KeyError):raise NotFound('归属方案无法核对，请先处理范围或版本冲突') from None
 explanations = {
  'overtime_approval': '实际加班还需匹配已启用的交集规则',
  'schedule': '重算时核对相邻有效排班',
  'punch': '重算时核对相邻有效排班及明确归属的打卡',
  'leave_attendance': '重算时核对相邻有效排班，已批准请假与班次净工作时间重合的部分记在排班日，假期额度按额度规则另算',
  'leave_quota': '按请假开始日期核对方案。匹配后，跨年时段按实际发生年度分账，审批时复核预占依据',
  'makeup': '按目标排班日期匹配方案。批准时复核实际日期时间、已有卡片及补卡规则',
 }
 explanation = explanations.get(payload.scenario, '重算时核对当前资料')
 return {'selected':out(*chosen) if chosen else None,'reason':'仅核对归属方案；'+explanation+'。按当前档案匹配，不包含下级部门，不还原历史任职；停止的高优先级方案不回落' if chosen else '没有匹配的已接入方案，不自动启用或覆盖旧规则'}
