"""可信加班申请完成：与审批同事务落库，不计算有效加班或补偿。"""
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
from uuid import UUID
from sqlalchemy import select
from app.models.approval import FlowInstance,OvertimeApprovalEffect
from app.models.attendance import AttendanceSpecial,AttendanceChange
from app.models.system import User,Employee
from app.services.request_contract import RESERVED,normalize_detail,payload_hash,minute
from app.services.approval_completion import CompletionError


def interval(detail):
    start=date.fromisoformat(detail['ot_date']);a=minute(detail['start_time']);b=minute(detail['end_time'],True)
    return start,start+timedelta(days=int(b<=a)),a,b


async def changed(db,row):
    from app.services.attendance_locks import protect_overtime
    await protect_overtime(db, row)
    db.add(AttendanceChange(employee_id=row.employee_id,start_date=row.start_date,end_date=row.end_date,
        special_record_id=row.id,reason='加班申请生效或取消，请核对考勤并重新计算'))
    await db.flush()


async def complete_overtime(db,inst):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await db.flush()
    inst=(await db.execute(select(FlowInstance).where(FlowInstance.id==inst.id).with_for_update().execution_options(populate_existing=True))).scalar_one()
    if inst.status not in ('pending','approved'):raise CompletionError('该申请尚未通过，不能生成加班记录')
    form=inst.form_snapshot or {};meta=form.get('_request') or {}
    if not isinstance(meta,dict) or meta.get('version')!=1:raise CompletionError('原申请缺少可靠来源，请核对后重新发起')
    try:source=str(UUID(meta['source_id']))
    except (KeyError,ValueError,TypeError,AttributeError):raise CompletionError('加班申请来源异常，请联系管理员核对') from None
    if not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:')) or inst.business_id!='myreq-'+source:
        raise CompletionError('这张历史申请尚未接入加班生效，请核对后重新发起')
    owner=meta.get('owner_employee_id')
    user=(await db.execute(select(User).where(User.id==inst.applicant_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if type(owner) is not int or user is None or user.status!='active' or owner!=user.employee_id or owner!=form.get('applicant_employee_id'):
        raise CompletionError('申请人的员工关联已变化，请联系管理员核对；本次审批未保存')
    emp=(await db.execute(select(Employee).where(Employee.id==owner).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if emp is None or emp.status not in ('active','probation'):raise CompletionError('申请员工当前不在职，请先核对')
    try:detail=normalize_detail('overtime',{k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
    except ValueError as exc:raise CompletionError(str(exc)) from None
    checksum=payload_hash('overtime',form.get('title'),detail,owner)
    if checksum!=meta.get('last_payload_hash',meta.get('payload_hash')):raise CompletionError('申请内容与来源记录不一致，请联系管理员核对')
    start,end,a,b=interval(detail)
    effect=await db.get(OvertimeApprovalEffect,inst.id)
    if effect:
        row=await db.get(AttendanceSpecial,effect.special_record_id)
        if effect.source_id!=source or effect.payload_hash!=checksum or effect.detail!=detail or row is None:
            raise CompletionError('已有加班生效记录与申请不一致，不能覆盖原记录')
        if (row.special_type,row.employee_id,row.approval_instance_id,row.start_date,row.end_date,row.start_minute,row.end_minute,row.hours,row.reason)!=(
            'overtime',owner,inst.id,start,end,a,b,Decimal(detail['hours']),detail.get('note')):
            raise CompletionError('已有加班内容与申请不一致，不能覆盖原记录')
        if row.status!=('cancelled' if effect.cancelled_at else 'approved'):raise CompletionError('加班记录状态与生效记录不一致，请先核对')
        return row
    if inst.status=='approved':raise CompletionError('历史已通过申请不自动补写加班记录，请先核对')
    if (await db.execute(select(AttendanceSpecial.id).where(AttendanceSpecial.approval_instance_id==inst.id))).first():
        raise CompletionError('该申请已有其他专项记录，不能重复生成')
    from app.services.overtime_cap import check as check_cap
    try:cap_proof=await check_cap(db,emp,detail,exclude_instance_id=inst.id)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise CompletionError(str(exc) if isinstance(exc,ValueError) else '加班上限依据无法核对，请联系HR；本次审批未保存') from None
    if cap_proof is not None:
        inst.form_snapshot=dict(inst.form_snapshot,_overtime_cap_approval=cap_proof)
    row=AttendanceSpecial(employee_id=owner,special_type='overtime',start_date=start,end_date=end,start_minute=a,end_minute=b,
        hours=Decimal(detail['hours']),reason=detail.get('note'),approval_instance_id=inst.id,status='approved')
    db.add(row);await db.flush()
    db.add(OvertimeApprovalEffect(instance_id=inst.id,source_id=source,special_record_id=row.id,payload_hash=checksum,detail=detail))
    from app.services.schedule_overtime_rest import completing
    await completing(db,row)
    await changed(db,row)
    return row


async def cancel(db,row,actor,reason):
    effect=(await db.execute(select(OvertimeApprovalEffect).where(OvertimeApprovalEffect.special_record_id==row.id).with_for_update())).scalar_one_or_none()
    if effect is None:raise CompletionError('该历史记录没有可靠审批生效记录，不能在这里取消，请先人工核对')
    inst=await db.get(FlowInstance,effect.instance_id)
    if inst is None or inst.status!='approved':raise CompletionError('原审批状态无法核对，不能取消')
    verify(effect,row,inst)
    if effect.cancelled_at:return True
    effect.cancelled_by=actor;effect.cancelled_at=datetime.now(timezone.utc);effect.cancel_reason=reason
    row.status='cancelled';await changed(db,row)
    return False


def verify(effect,row,inst):
    form=inst.form_snapshot or {};meta=form.get('_request') or {}
    try:
        detail=normalize_detail('overtime',{k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
        source=str(UUID(meta['source_id']))
    except (ValueError,KeyError,TypeError,AttributeError):raise CompletionError('原申请来源无法核对') from None
    start,end,a,b=interval(detail)
    if effect.detail!=detail or effect.source_id!=source or effect.payload_hash!=payload_hash('overtime',form.get('title'),detail,row.employee_id):
        raise CompletionError('原申请与加班生效记录不一致，请先核对')
    if (row.special_type,row.approval_instance_id,row.employee_id,row.start_date,row.end_date,row.start_minute,row.end_minute,row.hours,row.reason)!=(
        'overtime',inst.id,meta.get('owner_employee_id'),start,end,a,b,Decimal(detail['hours']),detail.get('note')) or row.status!=('cancelled' if effect.cancelled_at else 'approved'):
        raise CompletionError('加班记录与原申请不一致，不能修改')
