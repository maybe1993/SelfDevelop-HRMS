"""员工提交时确认合同版本，最终批准时在同一事务办理并保留条款。"""
from datetime import date, datetime, timezone
import hashlib
import hmac
import json

from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.employment_dates import SHANGHAI
from app.models.contract_effect import ContractApprovalEffect
from app.models.hr import Contract
from app.models.system import Employee, User
from app.services.approval_completion import CompletionError
from app.services.request_contract import RESERVED, lock_key, normalize_detail, payload_hash


TERM_FIELDS = ('contract_no', 'contract_type', 'contract_category', 'start_date', 'end_date',
               'signed_date', 'probation_months', 'renewal_count', 'terminated', 'terminated_date', 'remark')
DATE_FIELDS = ('start_date', 'end_date', 'signed_date')
LEGACY = '这张旧申请没有核对过合同条款，请驳回后另发新的合同申请。'
STALE = '原合同已变更，本次未办理。请驳回申请，由员工核对最新合同后重新提交。'


def terms(contract):
    values = {name: getattr(contract, name) for name in TERM_FIELDS}
    return {name: value.isoformat() if isinstance(value, date) else value for name, value in values.items()}


def _signature(purpose, data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hmac.new(get_settings().SECRET_KEY.encode(), purpose + b':' + raw, hashlib.sha256).hexdigest()


def contract_version(contract):
    return _signature(b'contract-version-v1', {
        'id': contract.id, 'employee_id': contract.employee_id, 'terms': terms(contract),
        'file_url': contract.file_url, 'updated_at': contract.updated_at.astimezone(timezone.utc).isoformat(),
    })


async def locked_contract(db, contract_id, employee_id):
    return await db.scalar(select(Contract).where(Contract.id == contract_id, Contract.employee_id == employee_id)
                           .with_for_update().execution_options(populate_existing=True))


async def ensure_number_available(db, number):
    if len(number) > 64:
        raise CompletionError('续签后的合同编号过长，请联系 HR 核对编号。')
    await db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': lock_key('contract-number:' + number)})
    if await db.scalar(select(Contract.id).where(Contract.contract_no == number).limit(1)) is not None:
        raise CompletionError('该合同编号已被使用，请核对合同台账后再办理。')


def checked_detail(inst):
    form = inst.form_snapshot or {}
    try:
        detail = normalize_detail('contract', {k: v for k, v in form.items() if k not in RESERVED and not k.startswith('_')})
    except ValueError as exc:
        raise CompletionError(LEGACY) from exc
    return detail, payload_hash('contract', form.get('title'), detail, form.get('applicant_employee_id'))


def _identity(inst, digest):
    form = inst.form_snapshot or {}
    meta = form.get('_request')
    if (not isinstance(meta, dict) or meta.get('version') != 1 or not isinstance(meta.get('source_id'), str)
            or inst.business_id != 'myreq-' + meta['source_id'] or inst.business_type != 'contract'
            or not inst.idempotency_key.startswith(('myreq:v1:', 'myreq:legacy:'))
            or meta.get('owner_employee_id') != form.get('applicant_employee_id')
            or meta.get('last_payload_hash', meta.get('payload_hash')) != digest):
        raise CompletionError('原申请的员工或条款已变化，请联系 HR 核对后重新提交。')
    return {'instance_id': inst.id, 'applicant_id': inst.applicant_id, 'employee_id': meta['owner_employee_id'],
            'source_id': meta['source_id'], 'payload_hash': digest}


async def _owner(db, inst, employee_id):
    employee = await db.scalar(select(Employee).where(Employee.id == employee_id)
                               .with_for_update(key_share=True).execution_options(populate_existing=True))
    user = await db.scalar(select(User).where(User.id == inst.applicant_id)
                           .with_for_update(read=True).execution_options(populate_existing=True))
    if (not employee or employee.status not in ('active', 'probation') or not user
            or user.status != 'active' or user.employee_id != employee_id):
        raise CompletionError('申请员工或账号状态已变，请联系 HR 核对后再办理。')


async def _source(db, employee_id, detail, *, submitting=False):
    if detail['contract_action'] == 'sign':
        return None
    row = await locked_contract(db, detail['contract_id'], employee_id)
    if row is None:
        raise CompletionError('没有找到本人的这份合同，请重新选择。')
    if contract_version(row) != detail['expected_contract_version']:
        raise CompletionError('原合同已变更，请刷新合同清单，核对最新条款后重新提交。' if submitting else STALE)
    return row


def _changes(detail, source=None):
    result = {k:v for k,v in detail.items() if k in TERM_FIELDS}
    for key in DATE_FIELDS:
        if key in result:
            result[key] = date.fromisoformat(result[key])
    if detail['contract_action'] == 'amend' and source is not None:
        return amendment_values(source, result)
    return result


def amendment_values(source, result):
    target_type = result.get('contract_type', source.contract_type)
    if result.get('contract_type') == 'open_ended':
        if result.get('end_date'):
            raise CompletionError('无固定期限合同不填写到期日，请核对后提交。')
        result['end_date'] = None
    elif target_type == 'open_ended' and 'end_date' in result:
        raise CompletionError('要设置到期日，请同时选择固定期限。')
    elif result.get('contract_type') == 'fixed_term' and source.contract_type != 'fixed_term' and not result.get('end_date'):
        raise CompletionError('从无固定期限改为固定期限时，请填写到期日。')
    return result


def _prospective(owner, source, detail):
    action = detail['contract_action']
    values = _changes(detail, source)
    if action == 'sign':
        values.setdefault('contract_type', 'fixed_term' if values.get('end_date') else 'open_ended')
        if (values['contract_type'] == 'fixed_term') != bool(values.get('end_date')):
            raise CompletionError('固定期限合同须填写到期日，无固定期限合同请留空。')
        values.setdefault('contract_category', 'labor')
        return Contract(employee_id=owner, renewal_count=0, terminated=False, **values)
    if source.terminated and (action != 'amend' or set(values) & {'start_date', 'end_date'}):
        raise CompletionError('原合同已经解除，请核对合同后选择适用的办理方式。')
    if action == 'renew':
        if values['start_date'] < source.start_date or (source.end_date and values.get('end_date')
                                                        and values['end_date'] <= source.end_date):
            raise CompletionError('续签起始日不能早于原合同起始日，续签到期日须晚于原合同到期日。')
        values.setdefault('signed_date', datetime.now(SHANGHAI).date())
        number = source.renewal_count + 1
        return Contract(employee_id=owner, contract_no=f'{source.contract_no}-R{number}', renewal_count=number,
                        terminated=False, contract_category='labor_renewal',
                        contract_type='fixed_term' if values.get('end_date') else 'open_ended', **values)
    if action == 'amend':
        start = values.get('start_date', source.start_date)
        end = values.get('end_date', source.end_date)
        if end and end < start:
            raise CompletionError('变更后的合同到期日不能早于起始日。')
        if not any(getattr(source, key) != value for key, value in values.items()):
            raise CompletionError('填写的条款与原合同相同，请核对需要变更的项目。')
    return source


async def capture(db, inst):
    detail, digest = checked_detail(inst)
    proof = _identity(inst, digest)
    owner = proof['employee_id']
    await _owner(db, inst, owner)
    row = await _source(db, owner, detail, submitting=True)
    proposed = _prospective(owner, row, detail)
    if detail['contract_action'] in ('sign', 'renew'):
        await ensure_number_available(db, proposed.contract_no)
    proof['source_contract_no'] = row.contract_no if row is not None else None
    proof['signature'] = _signature(b'contract-request-v1', proof)
    inst.form_snapshot = {**inst.form_snapshot, '_contract': proof}


def verified_proof(instance_id, form):
    if not isinstance(form, dict) or not isinstance(form.get('_contract'), dict):
        return None
    proof = dict(form['_contract'])
    signature = proof.pop('signature', None)
    if not isinstance(signature, str) or proof.get('instance_id') != instance_id:
        return None
    if not hmac.compare_digest(signature, _signature(b'contract-request-v1', proof)):
        return None
    meta = form.get('_request')
    if not isinstance(meta, dict) or meta.get('owner_employee_id') != proof.get('employee_id') or meta.get('source_id') != proof.get('source_id'):
        return None
    business = {k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')}
    try:
        detail = normalize_detail('contract', business)
    except ValueError:
        return None
    if payload_hash('contract', form.get('title'), detail, form.get('applicant_employee_id')) != proof.get('payload_hash'):
        return None
    return {**proof, 'signature': signature}


def public_form(instance_id, form):
    result = {k:v for k,v in (form or {}).items() if not k.startswith('_') and k != 'source_contract_no'}
    proof = verified_proof(instance_id, form)
    if proof and proof['source_contract_no'] is not None:
        result['source_contract_no'] = proof['source_contract_no']
    return result


async def complete(db, inst):
    proof = verified_proof(inst.id, inst.form_snapshot)
    if not proof:
        raise CompletionError(LEGACY)
    detail, digest = checked_detail(inst)
    owner = proof['employee_id']
    if any(proof.get(k) != v for k,v in _identity(inst, digest).items()):
        raise CompletionError('原申请与待办合同条款不一致，请联系 HR 核对。')
    existing = await db.get(ContractApprovalEffect, inst.id)
    if existing:
        if existing.source_signature != proof['signature'] or existing.employee_id != owner:
            raise CompletionError('已办理的合同与申请不一致，请联系 HR 核对。')
        return existing
    if inst.status != 'pending':
        raise CompletionError('这张申请已经结束，请核对原记录。')
    await _owner(db, inst, owner)
    source = await _source(db, owner, detail)
    if proof['source_contract_no'] != (source.contract_no if source else None):
        raise CompletionError(STALE)
    before = terms(source) if source else None
    result = _prospective(owner, source, detail)
    action = detail['contract_action']
    if action in ('sign', 'renew'):
        await ensure_number_available(db, result.contract_no)
        db.add(result)
    elif action == 'amend':
        for key, value in _changes(detail, source).items():
            setattr(result, key, value)
    else:
        result.terminated = True
        result.terminated_date = datetime.now(SHANGHAI).date()
        if detail.get('remark'):
            result.remark = detail['remark']
    await db.flush()
    effect = ContractApprovalEffect(instance_id=inst.id, employee_id=owner, operation=action,
                                   source_contract_id=source.id if source else None, result_contract_id=result.id,
                                   source_signature=proof['signature'], before_terms=before, after_terms=terms(result))
    db.add(effect)
    await db.flush()
    return effect


def employee_terms(snapshot):
    # 原合同备注可能包含 HR 的内部说明；本人可以查看自己在本次申请中填写的备注。
    return {key:value for key,value in snapshot.items() if key != 'remark'} if snapshot else None


def effect_view(effect):
    return {'operation':effect.operation, 'source_contract_no':(effect.before_terms or {}).get('contract_no'),
            'result_contract_no':effect.after_terms['contract_no'], 'before_terms':employee_terms(effect.before_terms),
            'after_terms':employee_terms(effect.after_terms)}
