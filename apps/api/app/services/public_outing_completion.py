"""外出、出差可信审批来源；保存与取消来源，不直接写日报或工资；已绑定的公出单列方案按输入摘要提示重算。"""
from datetime import date,datetime,timezone
from uuid import UUID
from sqlalchemy import select
from app.models.approval import FlowInstance,PublicOutingApprovalEffect
from app.models.attendance import AttendanceSpecial
from app.models.system import User,Employee
from app.services.request_contract import RESERVED,normalize_detail,payload_hash,minute
from app.services.approval_completion import CompletionError

KINDS=('outing','business_trip')
MESSAGE='已保存批准来源；是否形成外出或出差单列分钟，须另行明确计时方案并正常重算。不会自动补卡、消除异常或产生工资、调休。'

def source(inst):
    form=inst.form_snapshot or {};meta=form.get('_request') or {}
    try:
        if inst.business_type not in KINDS or not isinstance(meta,dict) or meta.get('version')!=1:raise ValueError()
        sid=str(UUID(meta['source_id']));owner=meta['owner_employee_id']
        if type(owner) is not int or owner<=0 or owner!=form.get('applicant_employee_id'):raise ValueError()
        if not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:')) or inst.business_id!='myreq-'+sid:raise ValueError()
        detail=normalize_detail(inst.business_type,{k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
        checksum=payload_hash(inst.business_type,form.get('title'),detail,owner)
        if checksum!=meta.get('last_payload_hash',meta.get('payload_hash')):raise ValueError()
    except (ValueError,KeyError,TypeError,AttributeError):
        raise CompletionError('公出原申请来源或内容无法核对，请联系HR核对后重新发起；本次未保存') from None
    return sid,owner,detail,checksum

def values(kind,owner,iid,detail):
    if kind=='outing':
        start=end=date.fromisoformat(detail['date']);a=minute(detail['start_time']);b=minute(detail['end_time'],True)
    else:
        start=date.fromisoformat(detail['start_date']);end=date.fromisoformat(detail['end_date'])
        a,b=(minute(detail['start_time']),minute(detail['end_time'])) if detail.get('time_mode')=='specified' else (0,1440)
    return dict(special_type=kind,employee_id=owner,approval_instance_id=iid,start_date=start,end_date=end,
                start_minute=a,end_minute=b,hours=None,destination=detail['destination'],reason=detail.get('note'))

def verify(effect,row,inst):
    sid,owner,detail,checksum=source(inst)
    if (effect.source_id,effect.payload_hash,effect.detail)!=(sid,checksum,detail) or effect.instance_id!=inst.id:
        raise CompletionError('公出生效记录与原申请不一致，请联系HR核对')
    expected=values(inst.business_type,owner,inst.id,detail)
    if any(getattr(row,k)!=v for k,v in expected.items()) or row.status!=('cancelled' if effect.cancelled_at else 'approved'):
        raise CompletionError('公出记录与原申请不一致，不能覆盖或取消')

async def protect(db,row):
    from app.services.attendance_locks import protect as check
    # 保护申报日期范围，结束00:00仍核对结束日期；不推断考勤归属。
    await check(db,[row.employee_id],row.start_date,row.end_date)

async def complete_public_outing(db,inst):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db);await db.flush()
    inst=(await db.execute(select(FlowInstance).where(FlowInstance.id==inst.id).with_for_update().execution_options(populate_existing=True))).scalar_one()
    if inst.status not in ('pending','approved'):raise CompletionError('公出申请尚未通过，不能生成批准来源')
    sid,owner,detail,checksum=source(inst)
    user=await db.scalar(select(User).where(User.id==inst.applicant_id).with_for_update().execution_options(populate_existing=True))
    if user is None or user.status!='active' or user.employee_id!=owner:raise CompletionError('申请人的员工关联已变化，请先核对；本次审批未保存')
    emp=await db.scalar(select(Employee).where(Employee.id==owner).with_for_update().execution_options(populate_existing=True))
    if emp is None or emp.status not in ('active','probation'):raise CompletionError('申请员工当前不在职，请先核对')
    effect=await db.get(PublicOutingApprovalEffect,inst.id)
    if effect:
        row=await db.get(AttendanceSpecial,effect.special_record_id)
        if row is None:raise CompletionError('公出原记录缺失，请联系HR核对')
        verify(effect,row,inst);return row
    if inst.status=='approved':raise CompletionError('历史已通过公出不自动补写批准来源，请核对后重新发起')
    if await db.scalar(select(AttendanceSpecial.id).where(AttendanceSpecial.approval_instance_id==inst.id)):
        raise CompletionError('该申请已有专项记录，不能重复生成')
    row=AttendanceSpecial(**values(inst.business_type,owner,inst.id,detail),status='approved')
    await protect(db,row)
    db.add(row);await db.flush()
    db.add(PublicOutingApprovalEffect(instance_id=inst.id,source_id=sid,special_record_id=row.id,payload_hash=checksum,detail=detail))
    await db.flush();return row

async def cancel(db,row,actor,reason):
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>300:raise CompletionError('请填写不超过300字的取消原因')
    reason=reason.strip()
    effect=await db.scalar(select(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.special_record_id==row.id).with_for_update().execution_options(populate_existing=True))
    if effect is None:raise CompletionError('历史公出没有可靠审批生效记录，不能在这里取消，请先人工核对')
    inst=await db.get(FlowInstance,effect.instance_id)
    if inst is None or inst.status!='approved':raise CompletionError('原公出审批状态无法核对')
    verify(effect,row,inst)
    if effect.cancelled_at:return True
    await protect(db,row)
    effect.cancelled_by=actor;effect.cancelled_at=datetime.now(timezone.utc);effect.cancel_reason=reason;row.status='cancelled'
    await db.flush();return False

async def view(db,row,can_cancel=False):
    effect=await db.scalar(select(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.special_record_id==row.id))
    if effect is None:return dict(verified=False,can_cancel=False,message='历史公出尚无可靠审批生效记录，请HR核对；不会自动补写或改变考勤。')
    inst=await db.get(FlowInstance,effect.instance_id)
    if inst is None or inst.status!='approved':raise CompletionError('原公出审批状态无法核对')
    verify(effect,row,inst)
    return dict(verified=True,can_cancel=can_cancel and row.status=='approved',message=MESSAGE,instance_id=inst.id,
                source_id=effect.source_id,kind=row.special_type,detail=effect.detail,status=row.status,
                cancel_reason=effect.cancel_reason,cancelled_at=effect.cancelled_at.isoformat() if effect.cancelled_at else None)


async def timing_ignored_ids(db,rows):
    """仅完整可信的新公出来源不参与计时；旧或损坏记录仍走原保护。"""
    candidates=[r for r in rows if r.special_type in KINDS]
    if not candidates:return set()
    effects=(await db.scalars(select(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.special_record_id.in_([r.id for r in candidates])))).all()
    by_record={e.special_record_id:e for e in effects}
    instances={i.id:i for i in (await db.scalars(select(FlowInstance).where(FlowInstance.id.in_([e.instance_id for e in effects])))).all()}
    ignored=set()
    for row in candidates:
        effect=by_record.get(row.id);inst=instances.get(effect.instance_id) if effect else None
        if inst is None or inst.status!='approved':continue
        try:verify(effect,row,inst)
        except CompletionError:continue
        ignored.add(row.id)
    return ignored
