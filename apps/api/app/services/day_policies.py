"""统一归属方案管理；只有声明支持的组合可以明确用于重算。"""
from sqlalchemy import select, text
from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
from app.models.system import Employee,Position,Department
from app.services import day_policy_rules as rules
from app.services.rule_versions import digest

async def lock_quota_policy(db, *, changing=False):
 query = ("SELECT pg_advisory_xact_lock(hashtext('hrms-leave-quota-policy'))" if changing
          else "SELECT pg_advisory_xact_lock_shared(hashtext('hrms-leave-quota-policy'))")
 await db.execute(text(query))

async def references(db,value):
 kind=value['scope_type'];ids=set(value['scope_values'])
 if kind=='company':return
 model={'employee':Employee,'position':Position,'department':Department}[kind]
 found=set((await db.execute(select(model.id).where(model.id.in_(ids),model.status.in_(['active','probation'] if kind=='employee' else ['active'])))).scalars())
 if found!=ids:raise ValueError('适用范围含不存在或已停用资料，请核对')

async def load(db):
 versions=(await db.execute(select(AttendanceDayVersion).execution_options(populate_existing=True))).scalars().all()
 events=(await db.execute(select(AttendanceDayEvent).order_by(AttendanceDayEvent.id))).scalars().all()
 return versions,events

async def active(db):
 versions,events=await load(db)
 current=rules.windows(versions,events)
 for row,event,a,b in current:
  rules.supported(row.snapshot)
 return current

async def save(db,*,plan_id,value,start,end,actor):
 from app.services.attendance_freshness import lock_sources
 await lock_sources(db)
 rules.validate(value);await references(db,value)
 if end<start:raise ValueError('结束日期不能早于开始日期')
 if plan_id:
  plan=await db.get(AttendanceDayPlan,plan_id)
  if plan is None or plan.scenario!=value['scenario']:raise ValueError('方案不存在或场景不一致')
  prior=(await db.execute(select(AttendanceDayVersion).where(AttendanceDayVersion.plan_id==plan_id))).scalars().all()
  number=max((v.version for v in prior),default=0)+1
 else:
  plan=AttendanceDayPlan(scenario=value['scenario'],created_by=actor);db.add(plan);await db.flush();plan_id=plan.id;number=1
 row=AttendanceDayVersion(plan_id=plan_id,version=number,effective_from=start,effective_to=end,snapshot=value,digest=digest(value),created_by=actor)
 db.add(row);await db.flush();return row

async def action(db,*,version_id,kind,checksum,expected,actor):
 from app.services.attendance_freshness import lock_sources
 await lock_sources(db)
 row=(await db.execute(select(AttendanceDayVersion).where(AttendanceDayVersion.id==version_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
 if row is None or row.digest!=checksum:raise ValueError('版本已变化或不存在，请刷新')
 rules.verify(row);rules.supported(row.snapshot)
 if row.snapshot['scenario']=='leave_quota':await lock_quota_policy(db, changing=True)
 if kind!='stopped':await references(db,row.snapshot)
 versions,events=await load(db);previous=[e for e in events if e.version_id==row.id];last=previous[-1] if previous else None
 if kind not in ('enabled','stopped'):raise ValueError('请选择用于重算或暂停')
 if last and last.action==kind:return row,last,True
 if (last.id if last else 0)!=expected:raise ValueError('启用状态已变化，请刷新后重试')
 if kind=='stopped' and not last:raise ValueError('该版本尚未用于重算')
 published=[v for v in versions if v.plan_id==row.plan_id and any(e.version_id==v.id for e in events) and v.id!=row.id]
 if any(v.version>row.version or v.effective_from>row.effective_from for v in published):raise ValueError('不能重新启用已被新版本接替的版本；新版本开始日期不能早于已发布版本')
 from types import SimpleNamespace
 proposed=SimpleNamespace(id=max((e.id for e in events),default=0)+1,version_id=row.id,action=kind)
 current=rules.windows(versions,events+[proposed])
 for i,(a,_,a1,a2) in enumerate(current):
  for b,_,b1,b2 in current[i+1:]:
   x,y=a.snapshot,b.snapshot
   if a.plan_id==b.plan_id or x['scenario']!=y['scenario'] or x['scope_type']!=y['scope_type'] or a1>b2 or b1>a2:continue
   if x['scope_type']=='company' or set(x['scope_values']) & set(y['scope_values']):raise ValueError('同场景、同级范围和日期已有其他归属方案；本次未启用')
 from app.services.attendance_locks import protect_policy
 await protect_policy(db,row.snapshot,row.effective_from,row.effective_to)
 # 新版本会从开始日接替同方案的旧范围，须同时保护被接替的锁定期间。
 for old in versions:
  if old.plan_id==row.plan_id and old.id!=row.id and old.effective_to>=row.effective_from:
   await protect_policy(db,old.snapshot,row.effective_from,old.effective_to)
 event=AttendanceDayEvent(version_id=row.id,action=kind,actor_id=actor);db.add(event);await db.flush()
 return row,event,False
