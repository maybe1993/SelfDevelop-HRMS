"""审批计时的可核对输入；坏来源按员工日期返回错误，不污染其他范围。"""
from datetime import timedelta
from sqlalchemy import select
from app.models.attendance import AttendanceSpecial
from app.models.approval import OvertimeApprovalEffect,FlowInstance
from app.services.overtime_completion import verify
from app.services.approval_completion import CompletionError
from app.services.rule_versions import digest


async def load(db,ids,start,end,expanded=False):
    rows=(await db.execute(select(AttendanceSpecial).where(AttendanceSpecial.employee_id.in_(ids),
        AttendanceSpecial.special_type=='overtime',AttendanceSpecial.start_date<=end,AttendanceSpecial.end_date>=start)
        .execution_options(populate_existing=True))).scalars().all()
    effects=(await db.execute(select(OvertimeApprovalEffect).where(OvertimeApprovalEffect.special_record_id.in_([r.id for r in rows]))
        .execution_options(populate_existing=True))).scalars().all()
    by_record={e.special_record_id:e for e in effects}
    instances=(await db.execute(select(FlowInstance).where(FlowInstance.id.in_([e.instance_id for e in effects]))
        .execution_options(populate_existing=True))).scalars().all()
    by_instance={i.id:i for i in instances};result={}
    for r in rows:
        e=by_record.get(r.id);inst=by_instance.get(e.instance_id) if e else None
        if r.status!='approved' and e is None:continue  # 历史已取消记录从未参与新路径
        error=None
        try:
            if e is None or inst is None or inst.status!='approved':raise CompletionError('加班记录缺少可靠的已通过审批来源，请先核对')
            verify(e,r,inst)
            form=inst.form_snapshot;meta=form.get('_request') or {}
            if inst.business_type!='overtime' or form.get('request_type')!='overtime' or form.get('applicant_employee_id')!=r.employee_id or e.payload_hash!=meta.get('last_payload_hash',meta.get('payload_hash')):
                raise CompletionError('原申请类型、人员或申请核对信息不一致，请先核对')
            if meta.get('version')!=1 or inst.business_id!='myreq-'+e.source_id or not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:')):
                raise CompletionError('原申请来源标记无法核对，请先核对')
            if not expanded and r.status=='approved' and r.start_date!=r.end_date:raise CompletionError('审批计时首批不支持跨日加班，请先核对')
        except CompletionError as exc:error=str(exc)
        except (ValueError,TypeError,KeyError,AttributeError):error='加班审批来源无法核对，请联系管理员；本次未重算'
        fingerprint=digest({'row':{c.name:getattr(r,c.name).isoformat() if hasattr(getattr(r,c.name),'isoformat') else str(getattr(r,c.name)) for c in r.__table__.columns},
            'receipt':{'source_id':e.source_id,'hash':e.payload_hash,'detail':e.detail,'cancelled':str(e.cancelled_at)} if e else None,
            'instance':{'status':inst.status,'form':inst.form_snapshot,'business_id':inst.business_id} if inst else None})
        day=max(start,r.start_date)
        while day<=min(end,r.end_date):
            item=result.setdefault((r.employee_id,day),{'records':[],'errors':[]})
            item['records'].append({'record_id':r.id,'instance_id':r.approval_instance_id,'source_id':e.source_id if e else None,
                'status':r.status,'start_minute':r.start_minute,'end_minute':r.end_minute,'fingerprint':fingerprint,**({'start_date':str(r.start_date),'end_date':str(r.end_date)} if expanded else {})})
            if error:item['errors'].append(error)
            day+=timedelta(days=1)
    for item in result.values():item['records'].sort(key=lambda r:r['record_id'])
    return result
