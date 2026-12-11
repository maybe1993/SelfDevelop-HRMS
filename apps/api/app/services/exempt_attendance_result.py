"""豁免后的考勤与原卡分开保存；核对有效后用于新工资试算。"""
import json
from app.services.attendance_punctuality import exempt_minutes
from app.services.rule_versions import digest
from app.services.overtime_intervals import subtract,merge
FIELDS=('standard_minutes','actual_minutes','late_minutes','early_leave_minutes','is_absent','is_missing_punch','exceptions','leave_minutes')
def original(row):
    if hasattr(row,'exception_flags'):
        return dict(standard_minutes=row.standard_minutes,actual_minutes=row.actual_minutes,late_minutes=row.late_minutes,early_leave_minutes=row.early_minutes,is_absent=row.absent,is_missing_punch=row.missing_punch,exceptions=','.join(row.exception_flags) or None,leave_minutes=row.leave_minutes)
    return {k:getattr(row,k) for k in FIELDS}

def calculate(row,entry):
    if not entry:return None,None
    raw=original(row);c=entry['coverage'];policy=entry['policy'];required=subtract(c['intervals']['work'],merge(c['intervals']['exempt_leave']+c['intervals']['deducted_leave']))
    lt, et = entry['tolerances']
    alert_late, alert_early = entry.get('alert_tolerances', entry['tolerances'])
    actual_late, actual_early = exempt_minutes(c, policy)
    late, early = max(0, (actual_late or 0) - lt), max(0, (actual_early or 0) - et)
    absent=missing=False
    if not policy['punch_exempt'] and required:
        absent=raw['is_absent'];missing=c['missing_punch']
    flags=[x for x in (raw['exceptions'] or '').split(',') if x and x not in {'absent','missing_punch','late','early','early_leave'}]
    flags += [key for key,value in [('absent',absent),('missing_punch',missing),
        ('late',(actual_late or 0)>alert_late),('early',(actual_early or 0)>alert_early)] if value]
    value=dict(standard_minutes=c['scheduled_minutes'],actual_minutes=c['candidate_minutes'],late_minutes=late,early_leave_minutes=early,is_absent=absent,is_missing_punch=missing,exceptions=','.join(flags) or None,leave_minutes=c['deducted_leave_minutes'],is_full_attendance=c['full_attendance_candidate'],rest_day=c['rest_day'])
    basis=json.loads(json.dumps(dict(entry['basis'],raw_result=raw,result=value),ensure_ascii=False));basis['digest']=digest(basis)
    return value,basis

def invalid(row):
    from app.services.attendance_closing_execution import invalid as closing_invalid
    if closing_invalid(row):return True
    from app.services.public_attendance_result import invalid as public_invalid
    if public_invalid(row):return True
    value=getattr(row,'exempt_result',None);basis=getattr(row,'exempt_basis',None)
    if value is None and basis is None:return False
    return not isinstance(value,dict) or not isinstance(basis,dict) or basis.get('result')!=value or basis.get('raw_result')!=original(row) or basis.get('digest')!=digest({k:v for k,v in basis.items() if k!='digest'})

def display(row):
    if getattr(row,'closing_result',None) is not None and not invalid(row):return row.closing_result
    if getattr(row,'public_result',None) is not None and not invalid(row):return row.public_result
    return row.exempt_result if getattr(row,'exempt_result',None) is not None and not invalid(row) else original(row)

def payload(row):
    if invalid(row):return None
    return getattr(row,'closing_result',None) or getattr(row,'public_result',None) or getattr(row,'exempt_result',None)

def payroll_explanation(detail):
    snapshot=getattr(detail,'attendance_snapshot',None)
    value=(snapshot.get('closing_attendance') or snapshot.get('public_attendance') or snapshot.get('exempt_attendance')) if isinstance(snapshot,dict) else None
    proof=getattr(detail,'absence_payroll_basis',None)
    if value and value.get('processing_kind')=='closing' and isinstance(proof,dict):
        if proof.get('digest')==digest({k:v for k,v in proof.items() if k!='digest'}):
            result=proof.get('result') or {}
            value=dict(value,absence_payroll_effect=result.get('pre_tax_effect'),
                       absence_tax_income_reduction=result.get('tax_income_reduction'))
    return value

def month_summary(rows):
    if not any(getattr(r,'exempt_result',None) is not None for r in rows):return None
    values=[display(r) for r in rows]
    result=dict(actual_days=round(sum(v['actual_minutes'] for v in values)/480,1),actual_minutes=sum(v['actual_minutes'] for v in values),late_minutes=sum(v['late_minutes'] for v in values),early_leave_minutes=sum(v['early_leave_minutes'] for v in values),absent_days=sum(bool(v['is_absent']) for v in values),missing_punch_days=sum(bool(v['is_missing_punch']) for v in values))
    return result

def month_payload(row):
    from app.services.attendance_inputs import digest as month_digest
    public=getattr(row,'public_summary',None);snapshot=getattr(row,'input_snapshot',None)
    if public is not None:
        return public if isinstance(public,dict) and isinstance(snapshot,dict) and snapshot.get('public_summary_digest')==month_digest(public) else None
    value=getattr(row,'exempt_summary',None);snapshot=getattr(row,'input_snapshot',None)
    return value if isinstance(value,dict) and isinstance(snapshot,dict) and snapshot.get('exempt_summary_digest')==month_digest(value) else None
