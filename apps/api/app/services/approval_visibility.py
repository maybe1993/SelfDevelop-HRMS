"""审批内容逐项显示；本人申请另走已核对身份的本人入口。"""
from copy import deepcopy
from app.services.field_visibility import FIELD_CATALOG, RULES, field_mode, display_value
from app.services.request_contract import SCHEMAS, TimedTripDetail

PAY = 'payroll:view_amount'
INSURANCE = 'insurance:view_base'
OTHER = 'flow:view_other_sensitive'
APPROVAL_CODES = frozenset(row['code'] for row in FIELD_CATALOG if 'approval' in row['contexts'])
PUBLIC = {'applicant_employee_id','applicant_id','applicant_name','employee_id','employee_no',
          'user_id','request_type','business_type','business_id','status','action_count','template_version_id'}
CONTACT = {'phone','mobile','mobile_phone','telephone','email','address','emergency_contact',
           'emergency_phone','contact_phone','applicant_phone'}
IDENTITY = {'id_card','id_card_masked','id_number','identity_number','identity_card','identity_card_number',
            'certificate_no','身份证号','身份证号码'}
BANK = {'bank_account','bank_card','bank_card_no','bank_account_no','account_number','银行账号','银行卡号'}
DATES = {'birth_date','hire_date','leave_date','last_work_date','last_pay_date','tenure','employed_months','employment_date'}
MONEY = {'amount','salary','old_salary','new_salary','salary_before','salary_after','old_amount','new_amount',
         'monthly_salary','annual_salary','base_salary','gross_pay','net_pay','tax','unit_price','piecework_pay',
         'price','工资','调整前工资','调整后工资'}
BASES = {'declared_base','si_base','hf_base','si_employee','hf_employee','employer_total','employee_total',
         'insurance_base','base_used','old_base','new_base','社保基数','公积金基数'}
BUSINESS_FIELDS = {'title','note','reason','effective_date','department_id','position_id','manager_id',
                   'contract_no','contract_type','start_date','end_date','signed_date','probation_months',
                   'course_id','training_plan_id','plan_id','date','target_department_name','target_position_name'}
WRAPPERS = {'detail','details','data','form','parameters','payload'}
INTERNAL_KEYS = {'_request','_definition','_leave_charge','_overtime_cap_submit','_makeup_target','_makeup_result','_personnel'}


def _base(kind):
    return PAY if kind == 'salary_adjust' else INSURANCE if kind == 'si_change' else OTHER


def _field(key, kind, known):
    if key in CONTACT:
        return 'employee:view_contact', 'email' if key == 'email' else 'phone' if 'phone' in key or key == 'mobile' else 'text'
    if key in IDENTITY:
        return 'employee:view_identity', 'identity'
    if key in BANK:
        return 'employee:view_bank', 'bank'
    if key in DATES:
        return 'employee:view_dates', 'text'
    if key in MONEY:
        return PAY, 'text'
    if key in BASES:
        return INSURANCE, 'text'
    if key in known or key in BUSINESS_FIELDS:
        return _base(kind), 'text'
    return None, 'text'


def _project(kind, form, principal, *, instance_id=None):
    if not isinstance(form, dict):
        return {}, False, {OTHER}, {OTHER}, 1
    modes = {code:field_mode(principal, code, 'approval') for code in APPROVAL_CODES}
    all_visible = all(mode == 'visible' for mode in modes.values())
    known = set(SCHEMAS[kind].model_fields) if kind in SCHEMAS else set()
    if kind == 'schedule_change':
        from app.services.approval_step_fields import SCHEDULE_FIELDS
        known.update(SCHEDULE_FIELDS)
    if kind == 'contract':
        from app.services.contract_approval import verified_proof
        if not verified_proof(instance_id, form):
            # 旧合同申请可自由填写；未经核对的旧备注仍沿用原来的严格显示范围。
            known = set()
    if kind == 'salary_adjust':
        from app.services.salary_adjust_approval import verified_proof
        if not verified_proof(instance_id, form):
            known = set()
    if kind == 'business_trip':
        known.update(TimedTripDetail.model_fields)
    required = {_base(kind)}
    if kind == 'resign' and isinstance(form, dict) and ('last_work_date' in form or 'last_pay_date' in form):
        required.add('employee:view_dates')
    hidden = set()
    unregistered = 0

    def unknown(item):
        nonlocal unregistered
        unregistered += 1
        required.update(APPROVAL_CODES)
        if not all_visible:
            hidden.update(code for code,mode in modes.items() if mode != 'visible')
        return deepcopy(item) if all_visible else display_value(item,'hidden')

    def walk(value, inherited=None):
        if isinstance(value, list):
            return [walk(row,inherited) if isinstance(row,(dict,list)) else
                    display_value(row,modes[inherited]) if inherited else unknown(row) for row in value]
        result = {}
        for key, item in value.items():
            if kind == 'leave' and key == 'proof_id':
                continue
            if key in PUBLIC:
                result[key] = walk(item) if isinstance(item,(dict,list)) else deepcopy(item)
                continue
            if key.startswith('_'):
                if all_visible:
                    result[key] = deepcopy(item)
                elif key == '_makeup_target' and kind == 'makeup' and isinstance(item,dict) and modes[OTHER] == 'visible':
                    # 更正设备卡时，审批人需能核对原时刻；内部凭据不随之开放。
                    original = item.get('original_minute')
                    result[key] = {'original_minute':original} if type(original) is int else {}
                else:
                    if key in INTERNAL_KEYS:
                        result[key] = display_value(item, 'hidden')
                continue
            if key in WRAPPERS and isinstance(item,(dict,list)):
                result[key] = walk(item)
                continue
            code, style = _field(key,kind,known)
            if code is None:
                # 未登记的旧字段可能含任何一类内容，不按名称猜测直接开放。
                display_key = key if all_visible else f'hidden_field_{unregistered+1}'
                result[display_key] = unknown(item)
            else:
                if item is not None and item != '' and modes[code] != 'visible':
                    hidden.add(code)
                if item is not None and item != '' and code in {PAY,INSURANCE,'employee:view_bank'}:
                    required.add(code)
                result[key] = (walk(item,code) if isinstance(item,(dict,list)) and modes[code] == 'visible'
                               else display_value(item,modes[code],kind=style))
        return result

    result = walk(form)
    missing = {code for code in required if modes[code] != 'visible'}
    return result, not missing, hidden, missing, unregistered


def approval_row_view(row, principal, *, assigned=False):
    result = deepcopy(row)
    malformed = not isinstance(row.get('form'),dict)
    form, readable, hidden, _, unregistered = _project(row['business_type'],row.get('form'),principal,
        instance_id=row.get('instance_id', row.get('id')))
    if row['business_type'] == 'contract':
        from app.services.contract_approval import verified_proof
        form.pop('_contract', None)
        form.pop('source_contract_no', None)
        proof = verified_proof(row.get('instance_id', row.get('id')), row.get('form'))
        if proof and proof['source_contract_no'] is not None:
            form['source_contract_no'] = display_value(proof['source_contract_no'], field_mode(principal, OTHER, 'approval'))
    if row['business_type'] == 'salary_adjust':
        form.pop('_salary_adjust', None)
    if row['business_type'] == 'training':
        from app.services.training_request_names import NAME, verified_name
        # 旧自由字段不当作名称；原有未知内容的严格显示判断仍保留。
        form.pop(NAME, None)
        name = verified_name(row.get('instance_id', row.get('id')), row.get('form'))
        if name is not None:
            form[NAME] = display_value(name, field_mode(principal, OTHER, 'approval'))
    result['form'] = form
    if 'title' in result:
        result['title'] = form.get('title','')
    if 'applicant_name' in result:
        result['applicant_name'] = form.get('applicant_name','')
    result['content_hidden'] = bool(hidden)
    result['hidden_content_labels'] = sorted(RULES[code]['name'] for code in hidden)
    result['can_act'] = assigned and readable and principal.has_permission('portal:access')
    result['can_terminate'] = not assigned and readable and principal.has_permission('flow:write') and row.get('status','pending') == 'pending'
    result['review_message'] = ('申请内容格式不完整，请先由HR核对原单。' if malformed
        else '含旧格式的其他填写内容，请先核对原单含义再处理。' if readable and unregistered
        else None if readable else '申请中需要核对的内容当前不能完整查看，请联系管理员调整角色设置后再处理。')
    if row['business_type'] == 'si_change':
        result.update(can_act=False, can_terminate=False, review_message='旧参保申请只供查看。如需变更，请联系 HR。')
    return result


def require_approval_contents(principal, kind, form, *, instance_id=None):
    from app.api.deps import Forbidden, NotFound
    if not isinstance(form,dict):
        raise NotFound('申请内容格式不完整，请先由HR核对原单。')
    _, readable, _, missing, _ = _project(kind,form,principal,instance_id=instance_id)
    if not readable:
        code = sorted(missing or {OTHER})[0]
        raise Forbidden(code,'申请中需要核对的内容当前不能完整查看，请联系管理员调整角色设置后再处理。')
