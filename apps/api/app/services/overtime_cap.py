"""明确启用的周期加班上限；申请与最终生效同事务核对，不拦普通排班。"""
from datetime import timedelta
from types import SimpleNamespace
from sqlalchemy import select
from app.models.overtime_cap import OvertimeCapVersion,OvertimeCapEvent
from app.models.attendance import AttendancePeriod
from app.services import overtime_cap_rules as rules,overtime_cap_preview as preview
from app.services.rule_versions import digest
from app.services.schedule_period_rules import check_period
from app.services.overtime_completion import interval
from app.services.schedule_overtime_rest import attributed_day
POLICY='actual-application-union-v1'


def verify_scope(row):
 ids=row.employee_ids
 if not isinstance(ids,list) or not ids or len(ids)>200 or any(type(i) is not int or i<=0 for i in ids) or len(ids)!=len(set(ids)):
  raise ValueError('加班上限的员工名单无法核对，请联系HR')


def verify(row):
 verify_scope(row);v=row.snapshot
 if (not isinstance(v,dict) or v.get('policy')!=POLICY or digest(v)!=row.digest or
     v.get('source_id')!=row.source_id or v.get('employee_ids')!=row.employee_ids or
     v.get('start_date')!=str(row.start_date) or v.get('end_date')!=str(row.end_date) or
     row.end_date<row.start_date or (row.end_date-row.start_date).days>61 or not isinstance(v.get('period'),dict)):
  raise ValueError('加班上限版本无法核对，请联系HR；本次未保存')
 rules.threshold(v.get('ot_block_hours'))


async def candidates(db):
 rows=(await db.scalars(select(OvertimeCapVersion).execution_options(populate_existing=True))).all()
 events=(await db.scalars(select(OvertimeCapEvent).order_by(OvertimeCapEvent.id))).all()
 latest={e.version_id:e for e in events}
 return [(r,latest[r.id]) for r in rows if r.id in latest and latest[r.id].action!='stopped']


def review_digest(result):
 # 本次分钟边界及来源变化会改变items；不把两次请求之间经过的微秒当作资料变化。
 return digest(dict(source_digest=result.get('source_digest'),period_digest=result.get('period_digest'),
   date=result['as_of'][:10],start_date=result['start_date'],end_date=result['end_date'],items=result['items']))


async def review(db,row,employees):
 verify(row)
 periods=(await db.scalars(select(AttendancePeriod).where(AttendancePeriod.status=='active'))).all()
 result=await preview.evaluate(db,employees,row.start_date,row.end_date,rules.threshold(row.snapshot['ot_block_hours']))
 for item in result['items']:
  try:check_period(row.snapshot,periods,employees[item['employee_id']],row.start_date,row.end_date)
  except (ValueError,TypeError,KeyError) as exc:
   item['status']='needs_review';item['total_minutes']=None;item['issues'].append(str(exc))
 result.update(source_name=row.snapshot['name'],period_name=row.snapshot['period_name'],source_digest=row.digest,period_digest=digest(row.snapshot['period']))
 result['review_digest']=review_digest(result)
 return result


def reduction(old,new):
 """只有同一开始日、物理区间严格缩小才是减少；移时、移日和等长均重新检查。"""
 try:
  s,e,a,b=interval(old);x,y,c,d=interval(new)
  return s==x and a<=c and (y-x).days*1440+d<=(e-s).days*1440+b and ((y-x).days*1440+d-c)<((e-s).days*1440+b-a)
 except (ValueError,TypeError,KeyError):return False


async def check(db,employee,detail,*,exclude_instance_id=None,allow_reduction=False):
 from app.services.attendance_freshness import lock_sources
 await lock_sources(db)
 await db.refresh(employee)
 from app.services.overtime_calendar_limits import check as calendar_check
 calendar_limits=await calendar_check(db,employee,detail,exclude_instance_id)
 proof=await check_period_limit(db,employee,detail,exclude_instance_id,allow_reduction)
 if calendar_limits:
  return {**(proof or dict(policy=POLICY,decision='within_limit')), 'calendar_limits':calendar_limits}
 return proof


async def check_period_limit(db,employee,detail,exclude_instance_id,allow_reduction):
 if allow_reduction:return dict(policy=POLICY,decision='shortened_resubmission')
 start,end,a,b=interval(detail)
 relevant=[]
 for row,event in await candidates(db):
  if row.start_date>end or row.end_date<start:continue
  verify_scope(row)
  if employee.id not in row.employee_ids:continue
  relevant.append((row,event))
 if not relevant:return
 day=await attributed_day(db,SimpleNamespace(start_date=start,end_date=end,employee_id=employee.id))
 matched=[(row,event) for row,event in relevant if row.start_date<=day<=row.end_date]
 if not matched:return
 if len(matched)!=1:raise ValueError('同一日期有多个加班上限版本，请HR核对；本次未保存')
 row,event=matched[0];verify(row)
 if event.action!='enabled':raise ValueError('加班上限启停记录无法核对，请HR处理；本次未保存')
 periods=(await db.scalars(select(AttendancePeriod).where(AttendancePeriod.status=='active'))).all()
 check_period(row.snapshot,periods,employee,row.start_date,row.end_date)
 limit=rules.threshold(row.snapshot['ot_block_hours'])
 candidate=dict(employee_id=employee.id,day=day,intervals=rules.absolute(start,[[a,(end-start).days*1440+b]]))
 result=await preview.evaluate(db,{employee.id:employee},row.start_date,row.end_date,limit,
   exclude_instance_ids=() if exclude_instance_id is None else (exclude_instance_id,),candidate=candidate)
 item=result['items'][0]
 prefix=f'第{row.version}版周期加班上限（{row.start_date}至{row.end_date}）'
 if item['total_minutes'] is None:
  reason=item['issues'][0] if item['issues'] else '资料不齐'
  raise ValueError(prefix+'暂不能确认：'+reason+'；请联系HR核对，本次未保存')
 if item['total_minutes']>limit:
  raise ValueError(prefix+f"：合并去重后{item['total_minutes']}分钟，超过{limit}分钟；请缩短时段或联系HR核对，本次未保存")

 # 只有通过本次检查后才向调用者返回依据，由调用者随申请或批准同事务保存。
 return dict(policy=POLICY,decision='within_limit',version_id=row.id,event_id=event.id,digest=row.digest,employee_id=employee.id,start_date=str(row.start_date),end_date=str(row.end_date),threshold_minutes=limit,total_minutes=item['total_minutes'],input_digest=digest(result),checked_at=result['as_of'])
