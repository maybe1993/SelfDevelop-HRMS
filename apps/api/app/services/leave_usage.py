"""新请假的预占、使用和释放；调用者与审批结果在同一事务提交。"""
from datetime import date,timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal
import hashlib,json
from sqlalchemy import select
from app.models.attendance import LeaveUsage,LeaveQuota,LeaveRecord,LeaveType,ShiftSchedule,AttendanceShift
from app.models.system import Employee,User
from app.models.hr import PersonnelProfile
from app.services.leave_charge import calculate_charge,shift_from_row,bounds
from app.services import day_policies,day_policy_rules
from app.services.leave_balance_settings import overdraft_days, settings

class LeaveUsageError(ValueError):
    pass

async def lock_employee(db,employee_id):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    emp=(await db.execute(select(Employee).where(Employee.id==employee_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if emp is None:raise LeaveUsageError('员工资料不存在，请联系管理员核对')
    return emp

async def _owner(db,inst):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    owner=(inst.form_snapshot or {}).get('applicant_employee_id')
    user=(await db.execute(select(User).where(User.id==inst.applicant_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if not user or user.employee_id!=owner:raise LeaveUsageError('申请人关联的员工信息已变化，请核对后重新发起')
    emp=await lock_employee(db,owner)
    if emp.status not in ('active','probation'):raise LeaveUsageError('员工当前不在职，不能提交请假')
    return owner

async def quota_day_policy(db, employee_id, detail):
    """按申请开始日选择整单分账方案，批准时核对同一版本和启用事件。"""
    employee = await db.get(Employee, employee_id, populate_existing=True)
    if employee is None:
        raise LeaveUsageError('员工资料不存在，请联系管理员核对')
    try:
        await day_policies.lock_quota_policy(db)
        chosen = day_policy_rules.choose(
            await day_policies.active(db), employee,
            date.fromisoformat(detail['start_date']), 'leave_quota')
        if chosen is None:
            return None
        version, event = chosen
        if event.action == 'stopped':
            raise ValueError('请假额度分年方案已暂停，请联系HR核对')
        await day_policies.references(db, version.snapshot)
    except (ValueError, TypeError, KeyError) as exc:
        raise LeaveUsageError(f'请假额度归属无法核对：{exc}') from exc
    return {
        'version_id': version.id, 'version': version.version,
        'event_id': event.id, 'digest': version.digest, 'name': version.snapshot['name'],
        'method': version.snapshot['method'], 'selection_date': detail['start_date'],
    }


def manages_quota(leave_type):
    return (leave_type.allow_overdraft or leave_type.special_kind == 'compensatory' or leave_type.quota_mode != 'none' or leave_type.quota_calc_mode != 'none'
            or leave_type.annual_quota is not None)


async def profile_gender(db, employee_id, *, lock=False):
    query = select(PersonnelProfile.gender).where(PersonnelProfile.employee_id == employee_id)
    if lock:
        query = query.with_for_update(read=True)
    value = (await db.scalar(query) or '').strip().lower()
    return {'male':'male', 'm':'male', '男':'male', 'female':'female', 'f':'female', '女':'female'}.get(value)


def eligible_by_gender(kind, gender):
    return kind.gender_limit == 'none' or (gender is not None and kind.gender_limit == gender)


async def require_eligible_employee(db, employee_id, kind):
    if kind.gender_limit == 'none':
        return
    gender = await profile_gender(db, employee_id, lock=True)
    if gender is None:
        raise LeaveUsageError('员工档案中的性别尚未确认，请联系 HR 核对后再办理。')
    if not eligible_by_gender(kind, gender):
        raise LeaveUsageError(f'按当前员工档案，此员工不适用“{kind.name}”。请核对所选假别。')


def supports_personal_application(kind):
    return (kind.status == 'active' and not kind.is_public_rest and kind.special_kind in ('normal', 'compensatory')
            and kind.gender_limit in ('none', 'male', 'female')
            and (kind.special_kind == 'compensatory' or not kind.expiry_months))


async def calculate(db,employee_id,detail):
    lt=(await db.execute(select(LeaveType).where(LeaveType.key==detail['leave_type']).with_for_update())).scalar_one_or_none()
    if lt is None or lt.status!='active' or lt.is_public_rest:raise LeaveUsageError('该假别不存在、已停用或属于排班公休，请核对')
    comp = lt.special_kind == 'compensatory'
    if comp:
        from app.services.comp_credit import active_type
        try:
            available = await active_type(db)
        except ValueError as exc:
            raise LeaveUsageError(str(exc)) from None
        if available is None or lt.id != available.id:
            raise LeaveUsageError('请先核对公司当前启用的调休假别。')
    if not supports_personal_application(lt):
        raise LeaveUsageError('该假别还需要证明、人员限制、到期规则或调休来源核对，暂不能自动处理')
    if lt.require_proof and not detail.get('proof_id'):
        raise LeaveUsageError('该假别需要请假证明，请先上传证明原件。')
    await require_eligible_employee(db, employee_id, lt)
    shifts={}
    if lt.count_mode=='workday':
        first=date.fromisoformat(detail['start_date'])-timedelta(days=1);last=date.fromisoformat(detail['end_date'])
        rows=(await db.execute(select(ShiftSchedule,AttendanceShift).join(AttendanceShift,AttendanceShift.id==ShiftSchedule.shift_id).where(ShiftSchedule.employee_id==employee_id,ShiftSchedule.work_date>=first,ShiftSchedule.work_date<=last).order_by(ShiftSchedule.work_date).with_for_update())).all()
        for schedule,shift in rows:
            if shift.status!='active':raise LeaveUsageError(f'{schedule.work_date}引用了停用班次，请先更换排班')
            try:shifts[schedule.work_date]=shift_from_row(shift)
            except (ValueError,KeyError,TypeError) as exc:raise LeaveUsageError(f'班次无法计算：{exc}')
        if first not in shifts:raise LeaveUsageError(f'{first}没有有效排班，请补齐前一天排班，以核对跨夜请假')
    has_quota = manages_quota(lt) or (await db.execute(select(LeaveQuota.id).where(
        LeaveQuota.employee_id == employee_id, LeaveQuota.leave_type == lt.key).limit(1))).first() is not None
    quota_policy = await quota_day_policy(db, employee_id, detail) if has_quota else None
    try:calc=calculate_charge(detail,lt.count_mode,shifts,actual_year_split=quota_policy is not None,
                              hourly_quota=not comp and lt.balance_unit=='hour' and lt.key not in ('annual','maternity'))
    except ValueError as exc:raise LeaveUsageError(str(exc))
    days=Decimal(calc['days'])
    if days>366:raise LeaveUsageError('一次请假不能超过366天，请分段申请')
    if comp:
        config = settings(lt)
        factor = Decimal(60) if config['balance_unit'] == 'hour' else Decimal(480)
        step = config['balance_step'] * factor
        if step <= 0 or Decimal(calc['minutes']) % step:
            raise LeaveUsageError('调休时长不符合此假别的申请步长，请调整起止时间。')
    elif lt.balance_step is not None:
        amount = Decimal(calc['minutes']) / 60 if settings(lt)['balance_unit'] == 'hour' else days
        if amount % Decimal(str(lt.balance_step)):
            raise LeaveUsageError('请假时长不符合该假别的申请步长，请调整起止时间。')
    elif lt.min_unit=='day' or not lt.allow_half_day:
        if days!=days.to_integral_value():raise LeaveUsageError('该假别要求按整天请假，请调整起止时间')
    elif lt.min_unit=='half' and days*2!=(days*2).to_integral_value():raise LeaveUsageError('该假别要求按半天请假，请调整起止时间')
    if lt.max_continuous_days and days>lt.max_continuous_days:raise LeaveUsageError('本次请假超过该假别的单次上限')
    if lt.min_minutes and calc['minutes']<lt.min_minutes:raise LeaveUsageError('本次请假少于该假别规定的最短时间')
    if lt.step_minutes and calc['minutes']%lt.step_minutes:raise LeaveUsageError('请假时长不符合该假别规定的时间步长，请调整起止时间')
    policy={k:str(getattr(lt,k)) for k in ('count_mode','min_unit','allow_half_day','min_minutes','step_minutes','max_continuous_days','advance_notice_days','quota_mode','quota_calc_mode','annual_quota','special_kind')}
    if detail.get('proof_id'):
        policy['has_proof'] = 'yes'
    if lt.gender_limit != 'none':
        policy['gender_limit'] = lt.gender_limit
    if comp:
        policy.update({k:str(config[k]) for k in ('balance_unit','balance_step')})
    elif lt.balance_unit is not None or lt.balance_step is not None:
        policy.update(balance_unit=settings(lt)['balance_unit'], balance_step=str(lt.balance_step))
    calc['policy']=policy
    if quota_policy is not None:
        calc['quota_day_policy'] = quota_policy
    calc['fingerprint']=hashlib.sha256(json.dumps(calc,sort_keys=True).encode()).hexdigest()
    return calc,lt

async def _quota_rows(db,employee_id,kind):
    return {q.year:q for q in (await db.execute(select(LeaveQuota).where(LeaveQuota.employee_id==employee_id,LeaveQuota.leave_type==kind).order_by(LeaveQuota.year).with_for_update().execution_options(populate_existing=True))).scalars().all()}

async def _check_overlap(db,employee_id,calc,ignore=None,ignore_record_id=None):
    a,b=calc['interval']
    usages=(await db.execute(select(LeaveUsage).where(LeaveUsage.employee_id==employee_id,LeaveUsage.state.in_(('reserved','used'))))).scalars().all()
    for u in usages:
        if ignore is not None and u.id==ignore.id:continue
        x,y=u.calculation['interval']
        if a<y and x<b:raise LeaveUsageError('该时段已有审批中或已批准请假，请先核对，不能重复申请')
    rows=(await db.execute(select(LeaveRecord).where(LeaveRecord.employee_id==employee_id,LeaveRecord.status.in_(('pending','approved'))))).scalars().all()
    for r in rows:
        if r.id==ignore_record_id or (ignore is not None and r.id==ignore.leave_record_id):continue
        x=r.start_date.toordinal()*1440+r.start_minute;y=r.end_date.toordinal()*1440+r.end_minute
        if a<y and x<b:raise LeaveUsageError('该时段已有请假记录，请先核对，不能重复申请')

async def _managed(db,employee_id,kind,calc,lt,quotas):
    if lt.special_kind == 'compensatory':
        from app.services.comp_leave_usage import assign
        return await assign(db, employee_id, lt, calc, quotas)
    required=bool(quotas) or manages_quota(lt)
    if not required:return {}
    out={}
    for year,days in calc.get('quota_allocations', calc['allocations']).items():
        q=quotas.get(int(year))
        if q is None and lt.allow_overdraft:
            q = LeaveQuota(employee_id=employee_id, leave_type=kind, year=int(year), granted_days=0,
                           reserved_days=0, used_days=0, source='manual')
            db.add(q)
            await db.flush()
            quotas[int(year)] = q
        if q is None:raise LeaveUsageError(f'{year}年度尚未发放该假别额度，请先联系HR核对')
        from app.services.leave_reconciliation import require_review
        await require_review(db, q)
        out[year]=days
    return out

def check_available(lt, quotas, charges):
    if lt.special_kind == 'compensatory':
        return
    debt = Decimal(0)
    for year, q in quotas.items():
        remaining = q.granted_days - q.used_days - q.reserved_days - Decimal(charges.get(str(year), '0'))
        if remaining < 0:
            debt -= remaining
    if debt > overdraft_days(lt):
        raise LeaveUsageError('可用额度不足，请核对剩余额度和允许透支的上限。')


async def _release_locked(db,u):
    if u.state not in ('reserved','used'):return
    quotas=await _quota_rows(db,u.employee_id,u.leave_type)
    field='reserved_days' if u.state=='reserved' else 'used_days'
    for year,days in u.calculation.get('managed',{}).items():
        q=quotas.get(int(year));amount=Decimal(days)
        if q is None or getattr(q,field)<amount:raise LeaveUsageError('额度记录与原申请不一致，请联系HR核对')
        setattr(q,field,getattr(q,field)-amount)
    u.state='released';await db.flush()

async def reserve(db,inst):
    if inst.business_type!='leave':return
    if not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:')):
        raise LeaveUsageError('这张历史申请缺少可靠来源，请核对后重新发起，不能直接预占额度')
    owner=await _owner(db,inst)
    detail=dict(inst.form_snapshot);calc,lt=await calculate(db,owner,detail)
    if detail.get('proof_id'):
        from app.services.leave_proofs import bind_proof
        try:
            await bind_proof(db, detail['proof_id'], employee_id=owner, instance_id=inst.id)
        except ValueError as exc:
            raise LeaveUsageError(str(exc)) from None
    if lt.advance_notice_days and date.fromisoformat(detail['start_date'])<inst.created_at.astimezone(ZoneInfo("Asia/Shanghai")).date()+timedelta(days=lt.advance_notice_days):raise LeaveUsageError('未满足该假别规定的提前申请天数，请核对后重新发起')
    old=(await db.execute(select(LeaveUsage).where(LeaveUsage.instance_id==inst.id))).scalar_one_or_none()
    if old and old.state=='used':raise LeaveUsageError('该申请已经生效，不能重新占用额度')
    await _check_overlap(db,owner,calc,old)
    if old:await _release_locked(db,old)
    quotas=await _quota_rows(db,owner,detail['leave_type'])
    managed=await _managed(db,owner,detail['leave_type'],calc,lt,quotas)
    check_available(lt, quotas, managed)
    for year,days in managed.items():
        q=quotas[int(year)];amount=Decimal(days)
        q.reserved_days+=amount
    calc['managed']=managed
    u=old or LeaveUsage(instance_id=inst.id,employee_id=owner)
    u.leave_type=detail['leave_type'];u.state='reserved';u.calculation=calc
    if old is None:db.add(u)
    form=dict(inst.form_snapshot);form['days']=format(Decimal(calc['days']).normalize(),'f');form['_leave_charge']=calc;inst.form_snapshot=form
    await db.flush()
    return u

async def consume(db,inst,row):
    u=(await db.execute(select(LeaveUsage).where(LeaveUsage.instance_id==inst.id))).scalar_one_or_none()
    if u is None or u.state!='reserved':raise LeaveUsageError('这张申请尚未核对请假时长和额度，请驳回后重提；本次审批未保存')
    u.leave_record_id=row.id
    await db.flush()
    calc,lt=await calculate(db,u.employee_id,inst.form_snapshot)
    if inst.form_snapshot.get('proof_id'):
        from app.services.leave_proofs import require_bound_proof
        try:
            await require_bound_proof(db, inst.form_snapshot['proof_id'], employee_id=u.employee_id, instance_id=inst.id)
        except ValueError as exc:
            raise LeaveUsageError(str(exc)) from None
    if calc.get('quota_day_policy') != u.calculation.get('quota_day_policy'):
        raise LeaveUsageError('请假额度分年方案已变化，请驳回后重新提交核对；本次审批未保存')
    if calc['fingerprint']!=u.calculation['fingerprint']:raise LeaveUsageError('排班或假别规则已变化，请驳回后重新提交核对；本次审批未保存')
    quotas=await _quota_rows(db,u.employee_id,u.leave_type)
    # 批准时按原来预留的来源转为已用，包括等待审批时到期的来源。
    if lt.special_kind == 'compensatory':
        if not u.calculation.get('comp_sources'):
            raise LeaveUsageError('原调休申请缺少预占依据，请驳回并重新申请。')
        managed = u.calculation['managed']
    else:
        managed=await _managed(db,u.employee_id,u.leave_type,calc,lt,quotas)
    if managed!=u.calculation['managed']:raise LeaveUsageError('额度设置已变化，请驳回后重提核对')
    await _check_overlap(db,u.employee_id,calc,u)
    for year,days in managed.items():
        q=quotas[int(year)];amount=Decimal(days)
        if q.reserved_days<amount:raise LeaveUsageError('已预占额度与可用额度不一致，请联系HR核对')
        q.reserved_days-=amount;q.used_days+=amount
    u.state='used';u.leave_record_id=row.id;await db.flush()

async def release_instance(db,inst):
    if inst.business_type!='leave':return
    u=(await db.execute(select(LeaveUsage).where(LeaveUsage.instance_id==inst.id))).scalar_one_or_none()
    if u is None:return
    await lock_employee(db,u.employee_id)
    await _release_locked(db,u)

async def release_record(db,row):
    u=(await db.execute(select(LeaveUsage).where(LeaveUsage.leave_record_id==row.id))).scalar_one_or_none()
    if u:
        await lock_employee(db,row.employee_id)
        await _release_locked(db,u)

async def record_manual(db,row,calculate_from_times=False,proof_id=None):
    """有额度管理的HR代录也走同一账本；不绕过审批中预占。"""
    await lock_employee(db,row.employee_id)
    quotas=await _quota_rows(db,row.employee_id,row.leave_type)
    lt=(await db.execute(select(LeaveType).where(LeaveType.key==row.leave_type))).scalar_one_or_none()
    old=(await db.execute(select(LeaveUsage).where(LeaveUsage.leave_record_id==row.id))).scalar_one_or_none() if row.id else None
    managed=bool(quotas) or (lt and manages_quota(lt))
    if old is not None:
        proof_id = old.calculation.get('manual_proof_id')
    if lt and lt.require_proof and not proof_id:
        raise LeaveUsageError('该假别需要请假证明，请先上传证明原件。')
    if old is None and not proof_id and not managed and not calculate_from_times and not (lt and lt.balance_step is not None):
        if lt:
            await require_eligible_employee(db, row.employee_id, lt)
        await _check_overlap(db,row.employee_id,{'interval':[row.start_date.toordinal()*1440+row.start_minute,row.end_date.toordinal()*1440+row.end_minute]},ignore_record_id=row.id)
        return
    detail={'leave_type':row.leave_type,'start_date':row.start_date.isoformat(),'end_date':row.end_date.isoformat(),
        'start_time':f'{row.start_minute//60:02d}:{row.start_minute%60:02d}','end_time':f'{row.end_minute//60:02d}:{row.end_minute%60:02d}'}
    if proof_id:
        detail['proof_id'] = str(proof_id)
    calc,lt=await calculate(db,row.employee_id,detail)
    if row.id is not None and old is None:raise LeaveUsageError('这条历史请假没有可靠的额度生效记录，请先核对，不能直接恢复占用')
    await _check_overlap(db,row.employee_id,calc,old)
    if old and old.state=='used':return
    charges=await _managed(db,row.employee_id,row.leave_type,calc,lt,quotas)
    check_available(lt, quotas, charges)
    for year,days in charges.items():
        q=quotas[int(year)];amount=Decimal(days)
        q.used_days+=amount
    calc['managed']=charges;row.leave_days=Decimal(calc['days']);db.add(row);await db.flush()
    if proof_id:
        calc['manual_proof_id'] = str(proof_id)
        from app.services.leave_proofs import bind_proof, require_bound_proof
        try:
            check = require_bound_proof if old else bind_proof
            await check(db, proof_id, employee_id=row.employee_id, leave_record_id=row.id)
        except ValueError as exc:
            raise LeaveUsageError(str(exc)) from None
    u=old or LeaveUsage(employee_id=row.employee_id,leave_record_id=row.id)
    u.leave_type=row.leave_type;u.state='used';u.calculation=calc
    if old is None:db.add(u)
    await db.flush()

async def set_grant(db,employee_id,kind,year,amount,source,remark):
    await lock_employee(db,employee_id)
    amount=Decimal(str(amount))
    if not amount.is_finite() or amount<0 or amount!=amount.quantize(Decimal('.000001')):raise LeaveUsageError('发放额度请填写最多六位小数的有效非负数')
    q=(await _quota_rows(db,employee_id,kind)).get(year)
    if q is None:
        q=LeaveQuota(employee_id=employee_id,leave_type=kind,year=year,granted_days=amount,source=source,remark=remark);db.add(q)
    else:
        if amount<q.used_days+q.reserved_days:raise LeaveUsageError('发放额度不能少于已经使用和审批中预占的合计天数')
        q.granted_days=amount;q.source=source;q.remark=remark
    await db.flush()
    return q
