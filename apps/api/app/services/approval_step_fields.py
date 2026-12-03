"""流程管理员设置的步骤字段，与办理人的角色权限同时生效。"""
from app.services.approval_visibility import _field
from app.services.field_visibility import field_mode
from app.services.request_contract import LABELS, SCHEMAS, TimedTripDetail

LABEL_OVERRIDES = {
    'work_date': '排班日期', 'out_date': '下班打卡日期', 'out_time': '下班打卡时间',
    'correct_existing': '更正已有打卡', 'time_mode': '出差时间填写方式',
}
LEAVE_PERIOD = {'start_date', 'start_time', 'end_date', 'end_time'}
SYSTEM_FIELDS = {'expected_salary_version', 'expected_contract_version', 'time_mode'}


SCHEDULE_FIELDS = {'employee_name':'调班员工', 'work_date':'排班日期', 'old_shift_name':'原班次',
                   'new_shift_name':'新班次', 'reason':'调班原因', 'note':'补充说明'}


def step_field_catalog(kind):
    if kind == 'schedule_change':
        return [{'value':key, 'label':label, 'editable':key == 'note'} for key,label in SCHEDULE_FIELDS.items()]
    schema = TimedTripDetail if kind == 'business_trip' else SCHEMAS.get(kind)
    if schema is None:
        return []
    result = []
    for key in schema.model_fields:
        if key in SYSTEM_FIELDS:
            continue
        label = LABEL_OVERRIDES.get(key) or LABELS.get(key)
        if not label:
            continue
        # 请假天数按排班计算，证明原件的登记和查看使用专用入口。
        editable = key == 'note'
        result.append({'value': key, 'label': label, 'editable': editable})
    return result


def field_settings_errors(kind, definition):
    errors = []
    available = {f['value']: f for f in step_field_catalog(kind)}
    nodes = definition.get('nodes')
    if not isinstance(nodes, list):
        return []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict) or 'field_access' not in node:
            continue
        label = f'第 {index + 1} 步'
        policy = node['field_access']
        if node.get('type') not in ('approval', 'approve', 'fill', 'cc_or') or not isinstance(policy, dict):
            errors.append(f'{label}不能保存这组字段设置，请重新选择。')
            continue
        for key, rule in policy.items():
            field = available.get(key)
            if field is None:
                errors.append(f'{label}含有不属于这类申请的字段，请重新选择。')
                continue
            if (not isinstance(rule, dict) or set(rule) != {'mode', 'required'}
                    or rule['mode'] not in ('hidden', 'readonly', 'editable') or type(rule['required']) is not bool):
                errors.append(f'{label}的“{field["label"]}”设置不完整，请重新选择。')
                continue
            mode, required = rule['mode'], rule['required']
            if mode == 'hidden' and required:
                errors.append(f'{label}的“{field["label"]}”已隐藏，不能设为必填。')
            if mode == 'editable' and not field['editable']:
                if kind == 'leave' and key in LEAVE_PERIOD:
                    errors.append(f'{label}的请假时段由提交人填写。时段有误，请驳回给提交人修改后重新提交。')
                else:
                    errors.append(f'{label}的“{field["label"]}”只能查看。如有错误，请驳回给提交人修改。')
            if node['type'] == 'cc_or' and (mode == 'editable' or required):
                errors.append(f'{label}是抄送步骤，收件人只能查看“{field["label"]}”。')
    return errors


def field_access_for(principal, kind, node_definition):
    policy = node_definition.get('field_access')
    if policy is None:
        return None
    catalog = {f['value']: f for f in step_field_catalog(kind)}
    result = {}
    for key, rule in policy.items() if isinstance(policy, dict) else ():
        if not isinstance(rule, dict) or rule.get('mode') not in ('readonly', 'editable') or key not in catalog:
            continue
        code, _ = _field(key, kind, catalog)
        if not code or field_mode(principal, code, 'approval') == 'hidden':
            continue
        write = (rule['mode'] == 'editable' and catalog[key]['editable']
                 and field_mode(principal, code, 'approval') == 'visible')
        result[key] = {'mode': 'editable' if write else 'readonly', 'required': rule.get('required') is True}
    return result


def project_step_row(projected_row, node_definition, principal):
    """先使用现有角色和人员范围核对，再缩小到该步骤允许的字段。"""
    policy = field_access_for(principal, projected_row['business_type'], node_definition)
    if policy is None:
        return projected_row
    row = dict(projected_row)
    form = row.get('form') or {}
    row['form'] = {key: form[key] for key in policy if key in form}
    if 'proof_id' not in policy:
        row.pop('proof', None)
    row['field_access'] = policy
    return row


def check_step_input(kind, node_definition, principal, form, changes):
    """只有本步骤允许且角色可以查看原值的字段才能修改。零和否均为有效填写。"""
    policy = field_access_for(principal, kind, node_definition)
    if policy is None:
        if changes:
            raise ValueError('此步骤未开放字段修改。')
        return
    if not isinstance(changes, dict) or any(policy.get(k, {}).get('mode') != 'editable' for k in changes):
        raise ValueError('提交内容包含此步骤不能修改的字段，请刷新后核对。')
    merged = {**form, **changes}
    raw_policy = node_definition.get('field_access')
    if not isinstance(raw_policy, dict):
        raise ValueError('此步骤的字段设置无法核对，请联系流程管理员。')
    note_rule = raw_policy.get('note')
    if isinstance(note_rule, dict) and note_rule.get('mode') == 'editable':
        # 员工写的请假原因与本步骤要求填写的补充说明分别保留。
        merged['note'] = changes.get('note')
    for key, rule in raw_policy.items():
        if not isinstance(rule, dict) or type(rule.get('required')) is not bool:
            raise ValueError('此步骤的字段设置不完整，请联系流程管理员。')
        value = merged.get(key)
        if rule['required'] and (value is None or isinstance(value, str) and not value.strip()):
            if key not in policy:
                raise ValueError('此步骤有尚未填写且当前不能查看的必填项，请联系审批管理员。')
            label = LABEL_OVERRIDES.get(key) or LABELS.get(key, '申请内容')
            raise ValueError(f'“{label}”是此步骤的必填内容，需补齐后才能继续。')


def frozen_step(definition, key):
    for index, node in enumerate((definition or {}).get('nodes', [])):
        if isinstance(node, dict) and (node.get('id') or node.get('key') or f'node-{index + 1}') == key:
            return node
    # 无法确认步骤时，不提供任何表单字段。
    return {'field_access': {}}


async def apply_step_input(db, inst, node, principal, action, changes):
    """当前待办和申请已锁定。仅在同意或提交填写时接收该步骤的补充资料。"""
    from app.api.auth import ApiError
    from app.models.approval import FlowTemplateVersion

    if action != 'approve':
        if changes:
            raise ApiError('APPROVAL_STEP_FIELDS', '退回、驳回、转交或加签时不能同时填写申请资料。', status=422)
        return
    version = await db.get(FlowTemplateVersion, inst.template_version_id)
    step = frozen_step(version.definition if version else None, node.node_key)
    try:
        form = inst.form_snapshot or {}
        check_step_input(inst.business_type, step, principal, form, changes)
        if inst.business_type == 'leave' and (step.get('field_access') or {}).get('proof_id', {}).get('required'):
            from app.services.leave_proofs import require_bound_proof
            await require_bound_proof(db, form.get('proof_id'), employee_id=form.get('applicant_employee_id'),
                                      instance_id=inst.id)
        if changes:
            from app.services.approval_field_updates import apply_updates
            await apply_updates(db, inst, node, principal, changes)
    except ValueError as exc:
        raise ApiError('APPROVAL_STEP_FIELDS', str(exc), status=422) from None
