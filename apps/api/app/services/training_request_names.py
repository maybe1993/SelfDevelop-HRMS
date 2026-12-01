"""培训申请提交时的计划名称；只用于显示，不改变名额或审批权限。"""
from copy import deepcopy
import hashlib
import hmac
import json

from app.core.config import get_settings

KEY = '_training_plan'
NAME = 'training_plan_name'


def _signature(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return hmac.new(get_settings().SECRET_KEY.encode(), b'training-request-name-v1:' + raw, hashlib.sha256).hexdigest()


def _identity(instance_id, applicant_id, business_id, form):
    if not isinstance(form, dict) or not isinstance(form.get('_request'), dict):
        return None
    meta = form['_request']
    owner, plan = form.get('applicant_employee_id'), form.get('training_plan_id')
    digest = meta.get('last_payload_hash', meta.get('payload_hash'))
    source = meta.get('source_id')
    if (type(instance_id) is not int or type(applicant_id) is not int or type(owner) is not int
            or type(plan) is not int or min(instance_id, applicant_id, owner, plan) < 1
            or meta.get('version') != 1 or meta.get('owner_employee_id') != owner
            or not isinstance(source, str) or not source or business_id != 'myreq-' + source
            or not isinstance(digest, str) or len(digest) != 64):
        return None
    return dict(version=1, instance_id=instance_id, applicant_id=applicant_id,
                employee_id=owner, plan_id=plan, source_id=source, payload_hash=digest)


def capture(instance, plan):
    """调用者已锁定真实计划且核对本人；旧申请不补当前名称。"""
    if (instance.business_type != 'training' or not instance.idempotency_key.startswith(('myreq:v1:', 'myreq:legacy:'))
            or not isinstance(plan.title, str) or not plan.title.strip()):
        return
    proof = _identity(instance.id, instance.applicant_id, instance.business_id, instance.form_snapshot)
    if proof is None or proof['plan_id'] != plan.id:
        return
    proof['plan_name'] = plan.title
    proof['signature'] = _signature(proof)
    instance.form_snapshot = {**instance.form_snapshot, KEY: proof}


def verified_name(instance_id, form):
    if not isinstance(form, dict) or not isinstance(form.get(KEY), dict):
        return None
    meta = form.get('_request')
    if not isinstance(meta, dict):
        return None
    proof = form[KEY]
    expected = _identity(instance_id, proof.get('applicant_id'), 'myreq-' + str(meta.get('source_id')), form)
    if expected is None or any(proof.get(key) != value for key, value in expected.items()):
        return None
    if not isinstance(proof.get('plan_name'), str) or not proof['plan_name'].strip() or not isinstance(proof.get('signature'), str):
        return None
    raw = {key: value for key, value in proof.items() if key != 'signature'}
    try:
        return proof['plan_name'] if hmac.compare_digest(proof['signature'], _signature(raw)) else None
    except (TypeError, ValueError):
        return None


def own_form(instance_id, form):
    """在已核对的本人申请入口使用，不从当前目录补写历史名称。"""
    result = deepcopy(form) if isinstance(form, dict) else {}
    result.pop(NAME, None)
    result.pop(KEY, None)
    name = verified_name(instance_id, form)
    if name is not None:
        result[NAME] = name
    return result
