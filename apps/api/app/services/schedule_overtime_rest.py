"""休息日/节假日的可信已批准加班，只允许休息班；不计算加班工资。"""
from sqlalchemy import select
from app.models.attendance import AttendanceSpecial,AttendanceShift,ShiftSchedule
from app.models.approval import OvertimeApprovalEffect,FlowInstance
from app.models.system import Employee
from app.services import day_policies,day_policy_rules
from app.services.overtime_completion import verify
from app.services.approval_completion import CompletionError
from app.services.shift_definition import shift_from_row


async def attributed_day(db,row):
    if row.start_date==row.end_date:return row.start_date
    plans,events=await day_policies.load(db)
    plans=[p for p in plans if not isinstance(p.snapshot,dict) or p.snapshot.get('scenario')=='overtime_approval']
    windows=day_policy_rules.windows(plans,[e for e in events if e.version_id in {p.id for p in plans}])
    emp=await db.get(Employee,row.employee_id)
    chosen=day_policy_rules.choose(windows,emp,row.start_date,'overtime_approval') if emp else None
    if not chosen or chosen[1].action!='enabled':
        raise ValueError('跨夜加班需先明确启用审批加班归属方案，请到考勤设置核对')
    plan,_=chosen;day_policy_rules.supported(plan.snapshot)
    await day_policies.references(db,plan.snapshot)
    if plan.snapshot['method']!='start_day':raise ValueError('该跨夜加班归属方式尚未接入排班限制')
    return row.start_date


async def approved(db,ids,start,end):
    return (await db.scalars(select(AttendanceSpecial).where(AttendanceSpecial.employee_id.in_(ids),
        AttendanceSpecial.special_type=='overtime',AttendanceSpecial.status=='approved',
        AttendanceSpecial.start_date<=end,AttendanceSpecial.end_date>=start)
        .execution_options(populate_existing=True))).all()


async def trusted(db,row):
    receipt=await db.scalar(select(OvertimeApprovalEffect).where(OvertimeApprovalEffect.special_record_id==row.id))
    inst=await db.get(FlowInstance,receipt.instance_id) if receipt else None
    if receipt is None or inst is None or inst.status!='approved':
        raise ValueError('加班记录缺少可核对的已通过审批来源，请HR核对；原排班保留')
    verify(receipt,row,inst)
    form=inst.form_snapshot or {};meta=form.get('_request') or {}
    if (inst.business_type!='overtime' or form.get('request_type')!='overtime' or
        form.get('applicant_employee_id')!=row.employee_id or meta.get('version')!=1 or
        receipt.payload_hash!=meta.get('last_payload_hash',meta.get('payload_hash')) or
        inst.business_id!='myreq-'+receipt.source_id or not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:'))):
        raise ValueError('加班申请类型、人员或来源标记无法核对，请HR核对')


async def check_work(db,version,eid,day):
    for row in await approved(db,[eid],day,day):
        await trusted(db,row)
        if await attributed_day(db,row)==day:
            raise ValueError(f'{day} 是日历休息日或节假日，且已有生效的加班申请，只能排休息班')


async def require_rest(db,version,row):
    """完成服务只传已验证、尚在当前事务中的新加班；其他路径先核对凭据。"""
    from app.services import schedule_calendar as calendar
    day=await attributed_day(db,row)
    if not version.start_date<=day<=version.end_date:return
    await calendar.verify_current(db,version)
    item=version.snapshot['calendar_basis']['days'][(day-version.start_date).days]
    if item['kind'] not in ('rest','holiday'):return
    schedule=await db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==row.employee_id,ShiftSchedule.work_date==day))
    shift=await db.get(AttendanceShift,schedule.shift_id,populate_existing=True) if schedule else None
    if shift is None or shift.status!='active':raise ValueError(f'{day} 请先明确安排有效休息班，再批准加班或启用限制')
    if shift_from_row(shift).segments:
        raise ValueError(f'{day} 是日历休息日或节假日，已有工作班；请先改为休息班，本次加班批准或限制启用未保存')


async def check_existing(db,version):
    if not version.snapshot.get('ot_day_rest_only',False):return
    for row in await approved(db,version.employee_ids,version.start_date,version.end_date):
        await trusted(db,row)
        await require_rest(db,version,row)


async def completing(db,row):
    from app.services import schedule_calendar as calendar
    try:
        for version,event in await calendar.candidates(db):
            if isinstance(version.snapshot,dict) and version.snapshot.get('ot_day_rest_only',False) is False:continue
            if row.start_date>version.end_date or row.end_date<version.start_date:continue
            calendar.verify_scope(version)
            if row.employee_id not in version.employee_ids:continue
            calendar.verify(version)
            if not version.snapshot.get('ot_day_rest_only',False):continue
            if event.action!='enabled':raise ValueError('加班排班限制的启停记录无法核对')
            await require_rest(db,version,row)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise CompletionError(str(exc)) from None
