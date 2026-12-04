"""已启用归属方案的相邻排班、打卡与来源依据；只增加显式匹配的新路径。"""
from datetime import timedelta
from sqlalchemy import select
from app.models.system import Employee
from app.models.attendance import ShiftSchedule,AttendanceShift,PunchRecord,HolidayCalendar,AttendanceImportBatch
from app.services import day_policies,day_policy_rules
from app.services.rule_versions import digest
from app.services.actual_attendance_shifts import for_schedule
from app.services.attendance_calc import pair_punches,build_punches_by_employee
from app.services.punch_selection import from_record, conflicting_sides, overtime_boundaries, select_cards
from app.services.overtime_approved_inputs import load as approved_load

async def load(db,ids,start,end,ot_states):
 active=await day_policies.active(db)
 if not active:return {}
 a,b=start-timedelta(days=1),end+timedelta(days=1)
 employees=(await db.execute(select(Employee).where(Employee.id.in_(ids)).execution_options(populate_existing=True))).scalars().all()
 schedules=(await db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(ids),ShiftSchedule.work_date>=a,ShiftSchedule.work_date<=b).execution_options(populate_existing=True))).scalars().all()
 shifts=(await db.execute(select(AttendanceShift).where(AttendanceShift.id.in_({s.shift_id for s in schedules})).execution_options(populate_existing=True))).scalars().all()
 sm={s.id:s for s in shifts};mapping={(s.employee_id,s.work_date):sm.get(s.shift_id) for s in schedules}
 actual_shift = await for_schedule(db, mapping)
 punches=(await db.execute(select(PunchRecord, AttendanceImportBatch.authenticated_device)
     .outerjoin(AttendanceImportBatch, PunchRecord.import_batch_id == AttendanceImportBatch.id).where(PunchRecord.employee_id.in_(ids),PunchRecord.work_date>=a,PunchRecord.work_date<=b,
     PunchRecord.effective()).execution_options(populate_existing=True))).all()
 groups=build_punches_by_employee([from_record(p, device) for p, device in punches])
 from app.services.daily_time_intervals import history_records, history_token, punch_time_token
 histories=await history_records(db,ids,a,b)
 raw_groups={}
 for card,_ in punches:
  raw_groups.setdefault((card.employee_id,card.work_date),[]).append(card)
 holidays={r.holiday_date:r.kind for r in (await db.execute(select(HolidayCalendar).where(HolidayCalendar.holiday_date>=a,HolidayCalendar.holiday_date<=b))).scalars()}
 approval=await approved_load(db,ids,a,b,expanded=True)
 from app.services.overtime_execution import matches, uses_approval
 def selection(emp,day):
  return day_policy_rules.choose(active,emp,day)
 async def capable(emp,day):
  chosen=selection(emp,day);shift=mapping.get((emp.id,day))
  if chosen:await day_policies.references(db,chosen[0].snapshot)
  scene='holiday' if holidays.get(day)=='holiday' else 'work' if day in holidays else 'rest' if day.weekday()>=5 else 'work'
  if shift and shift.shift_kind=='rest' and scene!='holiday':scene='rest'
  kind={'work':'workday','rest':'restday','holiday':'holiday'}[scene]
  ot=[(r,e) for r,e in ot_states if matches(r,emp.id,day) and r.snapshot['rule_type']==kind]
  return bool(chosen and chosen[1].action=='enabled' and len(ot)==1 and ot[0][1].action=='enabled' and uses_approval(ot[0][0].snapshot['judge_mode']) and ot[0][0].snapshot['belong_mode']=='start_day')
 result={}
 for emp in employees:
  day=start
  while day<=end:
   chosen=selection(emp,day);tail_only=False
   if not chosen:
    from datetime import date
    tails=[r for r in approval.get((emp.id,day),{'records':[]})['records'] if r['start_date']<str(day)]
    if tails:
     chosen=selection(emp,date.fromisoformat(tails[0]['start_date']));tail_only=bool(chosen)
   if not chosen:day+=timedelta(days=1);continue
   await day_policies.references(db,chosen[0].snapshot)
   row,event=chosen;errors=[];neighbor=[];normalized={};used_punches={};timed={}
   for delta in (-1,0,1):
    d=day+timedelta(days=delta);shift=mapping.get((emp.id,d));cards=groups.get((emp.id,d),[]);used_punches[delta]=cards
    raw=None
    if shift:
     from app.services.attendance_inputs import shift_inputs
     raw=shift_inputs(shift)
    neighbor.append([str(d),raw,holidays.get(d),sorted([[p.punch_type,p.punch_minute,p.external_id] for p in cards])])
    if conflicting_sides(cards):neighbor[-1].append(sorted([p.record_id,p.source_system,p.authenticated_device] for p in cards))
    if (emp.id,day) in histories:
     history=histories.get((emp.id,d));raw_cards=raw_groups.get((emp.id,d),[])
     timed[delta]=(history,raw_cards)
     evidence=[]
     for card in sorted(raw_cards,key=lambda p:p.id):
      proof=punch_time_token(card)
      evidence.append([card.id,[value.isoformat() if hasattr(value,'isoformat') else value for value in proof] if proof else None])
     neighbor[-1].append([history_token(history) if history else None,evidence])
    try:
     if shift is None or shift.status!='active':raise ValueError('缺少相邻日期的有效排班；休息日也要明确排休息班')
     normalized[delta]=actual_shift(emp.id,d)
     if getattr(normalized[delta], 'latest_arrival', None) is not None:
      neighbor[-1].append([[s.start_minute,s.end_minute,s.kind] for s in normalized[delta].segments])
    except (ValueError,TypeError,KeyError):errors.append(f'{d}相邻排班无法核对，请先补齐或更换班次')
   sources=approval.get((emp.id,day),{'records':[],'errors':[]})
   records=[];source_errors=list(sources['errors'])
   for r in sources['records']:
    if r['start_date']!=str(day):
     from datetime import date
     if r['status']=='approved' and not await capable(emp,date.fromisoformat(r['start_date'])):source_errors.append('相邻加班缺少可确认的开始日方案与加班版本，请先核对')
     records.append(dict(r,tail=True));continue
    if tail_only and r['status']=='approved' and r['start_date']!=r['end_date']:source_errors.append('该加班开始日尚未启用归属方案，不能借用前一天方案')
    records.append(dict(r,tail=False))
   if event.action=='stopped':errors.insert(0,'该日归属方案已暂停，不能自动改用低优先级或旧方案')
   token={'policy_id':row.plan_id,'version_id':row.id,'version':row.version,'digest':row.digest,'event_id':event.id,'action':event.action,'tail_only':tail_only,'neighbor_digest':digest(neighbor),'sources':records,'errors':errors+source_errors}
   result[(emp.id,day)]={'token':token,'shifts':normalized,'punches':used_punches,'records':records,'errors':errors+source_errors,'name':row.snapshot['name'],'time_neighbors':timed}
   day+=timedelta(days=1)
 return result


def calculate(context, day, day_type, selection=None):
 from datetime import date
 from app.services.overtime_intervals import merge
 if context['errors']:raise ValueError(context['errors'][0])
 punches = context['punches']
 records = [r for r in context['records'] if r['status'] == 'approved' and not r.get('tail')]
 if records and conflicting_sides(punches[0]):
  accepted = []
  for record in records:
   start = record['start_minute']
   end = (date.fromisoformat(record['end_date']) - day).days * 1440 + record['end_minute']
   if not 0 <= start < 1440 or not start < end <= start + 1440:
    raise ValueError('审批区间超过开始日后24小时或起止异常，请先核对')
   span = (start, end)
   selected, evidence = select_cards(punches[0], overtime_boundaries(span, context['shifts'][0], day_type), irregular=context['shifts'][0].irregular)
   _, intervals, _ = _calculate(dict(context, punches=dict(punches) | {0: selected}, records=[record]), day, day_type)
   accepted.extend(intervals)
   if selection is not None:
    selection.append({'interval': list(span), 'cards': evidence})
  accepted = merge(accepted)
  return sum(y-x for x,y in accepted), accepted, '按各批准时段选择应打时刻最近的卡，保留跨夜归属核对'
 return _calculate(context, day, day_type)


def _calculate(context,day,day_type):
 from datetime import date
 from app.services.overtime_intervals import merge,subtract
 if context['errors']:raise ValueError(context['errors'][0])
 shifts=context['shifts'];punches=context['punches'];frames={};known={}
 for delta,cards in punches.items():
  for p in cards:
   if p.punch_type not in ('punch_in','punch_out') or type(p.punch_minute) is not int or not 0<=p.punch_minute<=2880:raise ValueError('打卡类型或跨日分钟无法确认，请先核对原记录')
  a,b=pair_punches(cards)
  if a is not None and (a>=1440 or a<0):raise ValueError('上班卡归属不明确，请先核对考勤日期')
  if a is not None and b is not None:
   if not a<b<=a+1440:raise ValueError('上下班卡未明确展开为同一考勤日的24小时内区间，请先核对')
   frames[delta]=(delta*1440+a,delta*1440+b)
  known[delta]=[delta*1440+p.punch_minute for p in cards]
 # 相邻排班重叠一律暂停，不猜哪一班有效。
 spans={delta:merge([(delta*1440+s.start_minute,delta*1440+s.end_minute) for s in shift.segments]) for delta,shift in shifts.items()}
 for x in spans:
  for y in spans:
   if x>=y:continue
   if any(min(b,d)>max(a,c) for a,b in spans[x] for c,d in spans[y]):raise ValueError('相邻日期排班重叠，本次整批未重算，请先核对班次')
 if 0 not in frames:return 0,[],'缺少完整上下班打卡，审批加班计0；请先核对打卡'
 a,b=frames[0]
 for delta in (-1,1):
  if delta in frames and min(b,frames[delta][1])>max(a,frames[delta][0]):raise ValueError('相邻考勤日打卡区间重叠，不能重复认领同一实际时段')
  if delta not in frames and any(a<t<b for t in known[delta]):raise ValueError('相邻日期存在归属不明的单侧打卡，请先核对')
 intervals=[]
 for r in context['records']:
  if r['status']!='approved' or r.get('tail'):continue
  x=r['start_minute'];y=(date.fromisoformat(r['end_date'])-day).days*1440+r['end_minute']
  if type(x) is not int or type(y) is not int or not 0<=x<1440 or not x<y<=x+1440:raise ValueError('审批区间超过开始日后24小时或起止异常，请先核对')
  intervals.append((max(x,a),min(y,b)))
 accepted=merge(intervals)
 if shifts[0].irregular:
  from app.services.irregular_attendance import pairs
  actual,_=pairs(((r.punch_minute,r.punch_type) for r in punches[0]))
  accepted=merge((max(x,s),min(y,e)) for x,y in accepted for s,e in actual)
 if day_type=='work':accepted=subtract(accepted,spans[0])
 if any(min(y,d)>max(x,c) for x,y in accepted for delta in (-1,1) for c,d in spans[delta]):raise ValueError('审批加班延伸到相邻班次，本次先暂停处理，请核对归属')
 def clock(m):
  offset,t=divmod(m,1440);return ('次日 ' if offset else '')+f'{t//60:02d}:{t%60:02d}'
 detail='、'.join(clock(x)+'至'+clock(y) for x,y in accepted) or '无'
 return sum(y-x for x,y in accepted),accepted,'接受区间：'+detail+'；按开始日方案与明确归属打卡求交；工作日剔除排班工作及休息段，相邻班次冲突暂停'
