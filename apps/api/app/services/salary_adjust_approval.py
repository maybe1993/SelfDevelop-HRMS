"""调薪申请采用原计薪方式和发放安排，只新增带生效日期的版本。"""
from collections import defaultdict
from copy import deepcopy
from datetime import date
from decimal import Decimal
import hmac

from sqlalchemy import select

from app.core.employment_dates import employment_day
from app.models.annual_payment import AnnualPaymentPlan
from app.models.hr import SalaryProfile
from app.models.salary_adjust_effect import SalaryAdjustApprovalEffect
from app.models.system import Employee, User
from app.services.approval_completion import CompletionError
from app.services.payroll_employment import last_pay_day
from app.services.request_contract import RESERVED, normalize_detail, payload_hash


LEGACY = '这张旧调薪申请没有核对原薪资依据，请另发新的调薪申请。'
CHANGED = '原薪资档案或年度发放安排已变化，请重新核对后提交。'


def _signed(value):
    from app.api.annual_payments import _signed as sign
    return sign({'purpose':'salary-adjust-approval-v1', 'value':value})


def _kind(profile):
    # 与工资试算的取用顺序相同：有效的正数月薪优先，零月薪且无年薪仍属于月薪。
    if (profile.monthly_salary is not None and profile.monthly_salary > 0
            or profile.monthly_salary is not None and profile.annual_salary is None):
        return 'monthly'
    if profile.annual_salary is not None:
        return 'annual'
    raise CompletionError('这一天没有可核对的月薪或年薪，请联系薪资经办核对。')


async def _basis(db, employee_id, day, *, lock=False):
    from app.api.annual_payments import _verify
    from app.api.hr import _salary_profile_values
    from app.api.auth import ApiError

    query = select(Employee).where(Employee.id == employee_id)
    if lock:
        # 与薪资档案、年度计划的正常保存使用同一员工锁，等待后重新读全部来源。
        query = query.with_for_update(key_share=True)
    emp = await db.scalar(query.execution_options(populate_existing=True))
    if not emp or emp.status not in ('active','probation'):
        raise CompletionError('这名员工目前不能办理调薪，请联系 HR 核对。')
    if emp.hire_date and day < employment_day(emp.hire_date):
        raise CompletionError('调薪生效日期不能早于入职日期。')
    try:
        end = last_pay_day(emp)
    except ValueError as exc:
        raise CompletionError(str(exc)) from None
    if end and day > end:
        raise CompletionError('调薪生效日期晚于最后计薪日期，请核对后再提交。')
    profiles = list((await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id == employee_id)
        .order_by(SalaryProfile.id).execution_options(populate_existing=True))).all())
    effective = [row for row in profiles if row.status == 'active' and row.effective_from <= day]
    if not effective:
        raise CompletionError('这一天没有生效的薪资档案，请联系薪资经办核对。')
    source = max(effective,key=lambda r:(r.effective_from,r.id))
    if source.currency != 'CNY':
        raise CompletionError('这份薪资档案没有使用人民币，请联系薪资经办核对。')
    values = [_salary_profile_values(p) for p in profiles]
    groups = defaultdict(list)
    plans = (await db.scalars(select(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == employee_id)
        .order_by(AnnualPaymentPlan.year,AnnualPaymentPlan.version).execution_options(populate_existing=True))).all()
    for row in plans:
        groups[row.year].append(row)
    forward = []
    for year, versions in groups.items():
        try:
            _verify(versions)
        except ApiError:
            raise CompletionError('年度发放安排的原记录无法核对，请联系薪资经办检查。') from None
        plan = versions[-1]
        if plan.salary_profiles == values:
            forward.append(plan)
        elif year >= day.year:
            raise CompletionError('年度发放安排尚未采用当前薪资档案，请先由薪资经办核对。')
        # 更早年度原已待核对的计划不因本次调薪被重新认定有效。
    token = _signed({'employee_id':employee_id, 'effective_date':day.isoformat(), 'profiles':values,
                     'plans':[(p.id,p.year,p.version,p.digest) for p in plans]})
    return source, profiles, forward, token


async def employee_basis(db, employee_id, day):
    if not 1900 <= day.year <= 9998:
        raise CompletionError('请选择有效的调薪年份。')
    source, _, _, token = await _basis(db,employee_id,day)
    return {'effective_date':day.isoformat(), 'salary_kind':_kind(source), 'expected_salary_version':token}


def _identity(inst):
    form = inst.form_snapshot or {}
    meta = form.get('_request')
    if (inst.business_type != 'salary_adjust' or not isinstance(meta,dict) or meta.get('version') != 1
            or not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:'))
            or not isinstance(meta.get('source_id'),str) or inst.business_id != 'myreq-'+meta['source_id']
            or meta.get('owner_employee_id') != form.get('applicant_employee_id')):
        raise CompletionError(LEGACY)
    try:
        detail = normalize_detail('salary_adjust', {k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
    except ValueError as exc:
        raise CompletionError(LEGACY) from exc
    owner = meta['owner_employee_id']
    digest = payload_hash('salary_adjust',form.get('title'),detail,owner)
    if digest != meta.get('last_payload_hash', meta.get('payload_hash')):
        raise CompletionError('调薪申请的内容与提交时不同，请重新核对。')
    return detail, {'instance_id':inst.id,'applicant_id':inst.applicant_id,'source_id':meta['source_id'],
                    'employee_id':owner,'payload_hash':digest}


async def _checked_source(db, inst, detail, proof):
    day = date.fromisoformat(detail['effective_date'])
    owner = proof['employee_id']
    source, profiles, plans, token = await _basis(db,owner,day,lock=True)
    user = await db.scalar(select(User).where(User.id == inst.applicant_id)
        .with_for_update(read=True).execution_options(populate_existing=True))
    if not user or user.status!='active' or user.employee_id!=owner:
        raise CompletionError('申请账号关联的员工已变化，请重新核对。')
    if not hmac.compare_digest(token,detail['expected_salary_version']):
        raise CompletionError(CHANGED)
    if _kind(source) != detail['salary_kind']:
        raise CompletionError('所填月薪或年薪与原计薪方式不同，变更工资方案请另行办理。')
    amount = Decimal(detail['new_amount'])
    if amount == (source.monthly_salary if detail['salary_kind']=='monthly' else source.annual_salary):
        raise CompletionError('新金额与原金额相同，请核对后再提交。')
    if detail['salary_kind']=='monthly' and amount==0 and source.annual_salary is not None:
        raise CompletionError('这份档案同时保留了年薪，月薪改成零会改变原计薪方式，请先核对工资方案。')
    return source, profiles, plans


async def capture(db, inst):
    detail, proof = _identity(inst)
    source, _, _ = await _checked_source(db,inst,detail,proof)
    proof['source_profile_id'] = source.id
    inst.form_snapshot = {**inst.form_snapshot, '_salary_adjust':{**proof,'signature':_signed(proof)}}


def verified_proof(instance_id, form):
    if not isinstance(form,dict) or not isinstance(form.get('_salary_adjust'),dict):
        return None
    proof = dict(form['_salary_adjust'])
    signature = proof.pop('signature', None)
    if not isinstance(signature,str) or proof.get('instance_id') != instance_id or not hmac.compare_digest(signature,_signed(proof)):
        return None
    meta = form.get('_request')
    if (not isinstance(meta,dict) or proof.get('employee_id') != form.get('applicant_employee_id')
            or proof.get('employee_id')!=meta.get('owner_employee_id') or proof.get('source_id')!=meta.get('source_id')):
        return None
    try:
        detail = normalize_detail('salary_adjust', {k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
    except ValueError:
        return None
    if payload_hash('salary_adjust',form.get('title'),detail,proof['employee_id']) != proof.get('payload_hash'):
        return None
    return {**proof,'signature':signature}


async def complete(db, inst, approver_id):
    from app.api.annual_payments import _signed as sign_plan, _values
    from app.api.hr import _salary_profile_values
    proof = verified_proof(inst.id, inst.form_snapshot)
    if not proof:
        raise CompletionError(LEGACY)
    detail, identity = _identity(inst)
    if any(proof.get(key)!=value for key,value in identity.items()):
        raise CompletionError('调薪申请的来源已变化，请重新核对。')
    existing = await db.get(SalaryAdjustApprovalEffect,inst.id)
    if existing:
        if existing.source_signature!=proof['signature'] or existing.employee_id!=proof['employee_id']:
            raise CompletionError('原调薪办理记录与本次申请不符，请薪资经办核对。')
        return existing
    if inst.status!='pending' or approver_id is None:
        raise CompletionError('调薪需由流程指定且能查看完整金额的审批人确认，请核对审批安排。')
    source, profiles, plans = await _checked_source(db,inst,detail,proof)
    if source.id!=proof['source_profile_id']:
        raise CompletionError(CHANGED)
    owner = proof['employee_id']
    day = date.fromisoformat(detail['effective_date'])
    kind, amount = detail['salary_kind'],Decimal(detail['new_amount'])
    profile = SalaryProfile(employee_id=owner,effective_from=day,
        monthly_salary=amount if kind=='monthly' else source.monthly_salary,
        annual_salary=amount if kind=='annual' else source.annual_salary,
        annual_payout_mode=source.annual_payout_mode,monthly_payout_ratio=source.monthly_payout_ratio,
        currency=source.currency,status='active',remark=source.remark)
    db.add(profile)
    await db.flush()
    # 年度工资会逐项验证所用的完整薪资档案。沿用已核对版本的月份、比例和期初；
    # 只追加一份采用新档案的版本，原计划、原工资和原税费一直保留。
    await db.refresh(profile)
    values = [_salary_profile_values(p) for p in sorted([*profiles,profile],key=lambda p:p.id)]
    versions = []
    for old in plans:
        row = AnnualPaymentPlan(employee_id=owner,year=old.year,version=old.version+1,
            month_ratios=deepcopy(old.month_ratios),salary_profiles=values,opening_balance=deepcopy(old.opening_balance),
            created_by=approver_id,reason='调薪审批通过，沿用原发放月份、比例和期初。')
        row.digest = sign_plan(_values(row))
        db.add(row)
        await db.flush()
        versions.append({'year':old.year,'source_plan_id':old.id,'new_plan_id':row.id})
    effect=SalaryAdjustApprovalEffect(instance_id=inst.id,employee_id=owner,approved_by=approver_id,
        source_profile_id=source.id,profile_id=profile.id,source_signature=proof['signature'],effective_date=day,
        salary_kind=kind,new_amount=amount,annual_plan_versions=versions)
    db.add(effect)
    await db.flush()
    return effect


def effect_view(effect):
    return {'salary_kind':effect.salary_kind,'new_amount':str(effect.new_amount),
            'effective_date':effect.effective_date.isoformat(),'profile_id':effect.profile_id}
