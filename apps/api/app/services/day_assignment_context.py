"""普通日报的排班、打卡与请假归属，核对方案版本及相邻日期资料。"""
from datetime import timedelta
from sqlalchemy import select
from app.models.system import Employee
from app.models.attendance import AttendanceShift,ShiftSchedule,PunchRecord,AttendanceImportBatch
from app.services import day_policies,day_policy_rules,day_assignment
from app.services.attendance_calc import build_punches_by_employee
from app.services.punch_selection import from_record, conflicting_sides, regular_boundaries, select_cards
from app.services.actual_attendance_shifts import for_schedule
from app.services.rule_versions import digest
from app.services.leave_work_minutes import intersecting_leave_intervals

SCENES = ('schedule', 'punch', 'leave_attendance')

async def load(db,ids,start,end,*,leave_map=None):
    active=await day_policies.active(db)
    active=[item for item in active if item[0].snapshot['scenario'] in SCENES]
    if not active:return {}
    if leave_map is None and any(item[0].snapshot['scenario']=='leave_attendance' for item in active):
        from app.api.attendance_schedule import load_approved_leave_intervals
        leave_map = await load_approved_leave_intervals(db, start, end, ids)
    leave_map = leave_map or {}
    a,b=start-timedelta(days=1),end+timedelta(days=1)
    employees=(await db.execute(select(Employee).where(Employee.id.in_(ids)).execution_options(populate_existing=True))).scalars().all()
    schedules=(await db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(ids),ShiftSchedule.work_date>=a,ShiftSchedule.work_date<=b).execution_options(populate_existing=True))).scalars().all()
    shifts=(await db.execute(select(AttendanceShift).where(AttendanceShift.id.in_({s.shift_id for s in schedules})).execution_options(populate_existing=True))).scalars().all()
    sm={s.id:s for s in shifts};mapping={(s.employee_id,s.work_date):s for s in schedules}
    actual_shift = await for_schedule(db, {key:sm.get(row.shift_id) for key,row in mapping.items()})
    records=(await db.execute(select(PunchRecord, AttendanceImportBatch.authenticated_device)
        .outerjoin(AttendanceImportBatch, PunchRecord.import_batch_id == AttendanceImportBatch.id).where(PunchRecord.employee_id.in_(ids),PunchRecord.work_date>=a,PunchRecord.work_date<=b,
        PunchRecord.effective()).execution_options(populate_existing=True))).all()
    groups=build_punches_by_employee([from_record(p, device) for p, device in records])
    raw_cards={}
    for p, device in records:
        raw_cards.setdefault((p.employee_id,p.work_date),[]).append(
            [p.id,p.source_system,p.external_id,p.punch_type,p.punch_minute])
    conflicts = {key for key, cards in groups.items() if conflicting_sides(cards)}
    if conflicts:
        from app.api.attendance_schedule import load_approved_leave_intervals
        leave_map = await load_approved_leave_intervals(db, a, b, ids)

    from app.services.attendance_inputs import shift_inputs
    result={}
    for emp in employees:
        day=start
        while day<=end:
            chosen={scene:day_policy_rules.choose(active,emp,day,scene) for scene in SCENES}
            chosen={scene:pair for scene,pair in chosen.items() if pair}
            if not chosen:day+=timedelta(days=1);continue
            for row,event in chosen.values():await day_policies.references(db,row.snapshot)
            errors=[];normalized={};punches={};neighbor=[]
            for delta in (-1,0,1):
                d=day+timedelta(days=delta);schedule=mapping.get((emp.id,d));shift=sm.get(schedule.shift_id) if schedule else None
                punches[delta]=groups.get((emp.id,d),[])
                neighbor.append([str(d),schedule.shift_id if schedule else None,
                                 shift_inputs(shift) if shift else None,
                                 sorted(raw_cards.get((emp.id,d),[])) if 'punch' in chosen else []])
                if 'punch' in chosen and (emp.id, d) in conflicts:
                    neighbor[-1].append(sorted([p.record_id, p.authenticated_device] for p in punches[delta]))
                try:
                    if shift is None or shift.status!='active':raise ValueError()
                    normalized[delta]=actual_shift(emp.id,d)
                except (ValueError,TypeError,KeyError) as exc:errors.append(str(exc) or f'{d}缺少可核对的相邻排班，请先补齐工作班或休息班')
            refs=[]
            for scene,(row,event) in chosen.items():
                refs.append({'scenario':scene,'policy_id':row.plan_id,'version_id':row.id,'version':row.version,
                             'digest':row.digest,'event_id':event.id,'action':event.action,'name':row.snapshot['name'],'method':row.snapshot['method']})
                if event.action=='stopped':errors.insert(0,f'该日{day_policy_rules.SCENES[scene][0]}归属方案已暂停，不能自动改用低优先级或旧方案')
            leave_digest = None
            try:
                if not errors:
                    spans=day_assignment.schedule_spans(normalized)
                    if any(getattr(s, 'latest_arrival', None) is not None for s in normalized.values()):
                        neighbor.append(['flexible',sorted(spans.items())])
                    if 'punch' in chosen:
                        selected = {}
                        for delta, cards in punches.items():
                            if conflicting_sides(cards):
                                target = regular_boundaries(day + timedelta(days=delta), normalized[delta],
                                                            leave_map.get(emp.id, []))
                                selected[delta] = select_cards(cards, target, irregular=normalized[delta].irregular)[0] if target else []
                            else:
                                selected[delta] = cards
                        day_assignment.punch_frames(selected)
                    if 'leave_attendance' in chosen:
                        leave_digest = digest(intersecting_leave_intervals(
                            day, normalized[0], leave_map.get(emp.id, [])))
            except (ValueError,TypeError,KeyError) as exc:errors.append(str(exc))
            token={'policy':'explicit-day-v1','work_date':str(day),'versions':refs,'neighbor_digest':digest(neighbor),'errors':errors}
            explanation='按报送考勤日归属，核对相邻班次和打卡，原始卡保留' if 'punch' in chosen else '按排班日期归属，核对相邻班次；打卡仍按原报送考勤日处理'
            if 'leave_attendance' in chosen:
                token['leave_digest'] = leave_digest
                explanation += '；已批准请假与班次净工作时间重合的部分记在排班日，重叠只计一次'
            result[(emp.id,day)]={'token':token,'errors':errors,'basis':'；'.join(f"{day_policy_rules.SCENES[r['scenario']][0]}：{r['name']}，版本{r['version']}" for r in refs)+'；'+explanation+'，冲突暂停'}
            day+=timedelta(days=1)
    return result


def basis(context):
    if not context:return None
    if context['errors']:raise ValueError(context['errors'][0])
    return dict(context['token'],basis=context['basis'])


async def tokens(db,ids,start,end):
    try:return {key:ctx['token'] for key,ctx in (await load(db,ids,start,end)).items()}
    except (ValueError,TypeError,KeyError):
        result={};day=start
        while day<=end:
            for eid in ids:result[(eid,day)]={'policy':'explicit-day-v1','error':'考勤归属方案无法核对'}
            day+=timedelta(days=1)
        return result
