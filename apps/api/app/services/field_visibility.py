"""角色的敏感内容显示规则；显示范围不授予页面或员工访问权限。"""
from copy import deepcopy


MODES = {'hidden': 0, 'masked': 1, 'visible': 2}
FIELD_CATALOG = (
    dict(code='payroll:view_amount', name='工资金额',
         contexts={'payroll': '工资页面及计算说明', 'piecework': '计件资料', 'approval': '审批表单'},
         modes=['hidden', 'visible']),
    dict(code='insurance:view_base', name='个人参保基数和金额',
         contexts={'insurance': '社保页面', 'approval': '审批表单'}, modes=['hidden', 'visible']),
    dict(code='employee:view_contact', name='联系方式',
         contexts={'personnel': '人员资料', 'approval': '审批表单'}, modes=['hidden', 'masked', 'visible']),
    dict(code='employee:view_identity', name='身份证件',
         contexts={'personnel': '人员资料', 'approval': '审批表单'}, modes=['hidden', 'masked', 'visible']),
    dict(code='employee:view_dates', name='个人日期和工龄',
         contexts={'personnel': '人员资料', 'organization': '基本员工资料', 'payroll': '工资个税任职依据', 'approval': '审批表单'},
         modes=['hidden', 'visible']),
    dict(code='employee:view_bank', name='银行收款账号',
         contexts={'approval': '审批表单', 'payroll': '工资收款资料和代发文件'}, modes=['hidden', 'masked', 'visible']),
    dict(code='employee:view_other_sensitive', name='其他人员填写内容',
         contexts={'personnel': '人员备注、过往单位和人事变动说明'}, modes=['hidden', 'visible']),
    dict(code='flow:view_other_sensitive', name='其他审批填写内容',
         contexts={'approval': '审批表单'}, modes=['hidden', 'visible']),
)
RULES = {r['code']: r for r in FIELD_CATALOG}


class FieldVisibilityError(ValueError):
    pass


def checked_policy(value):
    """空设置表示全部隐藏，不把遗漏或未知字段解释为完整可见。"""
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - set(RULES):
        raise FieldVisibilityError('敏感内容显示设置无效，请重新读取角色设置')
    result = {}
    for code, contexts in value.items():
        rule = RULES[code]
        if not isinstance(contexts, dict) or set(contexts) - set(rule['contexts']):
            raise FieldVisibilityError('所选显示入口无效，请重新读取角色设置')
        for context, mode in contexts.items():
            if not isinstance(mode, str) or mode not in rule['modes']:
                raise FieldVisibilityError('请选择隐藏、部分显示或完整显示，不要提交其他内容')
            result.setdefault(code, {})[context] = mode
    return result


def legacy_policy(permission_codes, *, is_super=False):
    """仅还原旧入口原本可见的内容；人员证件原来仍是部分显示。"""
    codes = set(permission_codes)
    result = {}
    def allow(code, context, mode='visible'):
        result.setdefault(code, {})[context] = mode
    if is_super:
        allow('employee:view_bank', 'payroll')
    if is_super or codes & {'employee:read', 'employee:write'}:
        allow('employee:view_contact', 'personnel')
        allow('employee:view_identity', 'personnel', 'masked')
        allow('employee:view_dates', 'personnel')
        allow('employee:view_dates', 'organization')
        allow('employee:view_other_sensitive', 'personnel')
    if is_super or codes & {'payroll:read', 'payroll:write', 'payroll:calculate', 'payroll:lock',
                            'payroll:adjust', 'payroll:issue_payslip', 'salary:write'}:
        allow('payroll:view_amount', 'payroll')
        allow('employee:view_dates', 'payroll')
    if is_super or codes & {'payroll:piecework_read', 'payroll:piecework_write', 'payroll:piecework_review'}:
        allow('payroll:view_amount', 'piecework')
    if is_super or codes & {'insurance:read', 'insurance:write'}:
        allow('insurance:view_base', 'insurance')
    if is_super or codes & {'flow:read', 'flow:write', 'portal:access'}:
        for rule in FIELD_CATALOG:
            if 'approval' in rule['contexts']:
                allow(rule['code'], 'approval')
    return checked_policy(result)


def merge_policies(policies):
    """多角色仅合并同一类内容、同一入口；不串到其他页面。"""
    result = {}
    for policy in policies:
        for code, contexts in checked_policy(policy).items():
            for context, mode in contexts.items():
                old = result.setdefault(code, {}).get(context, 'hidden')
                if MODES[mode] >= MODES[old]:
                    result[code][context] = mode
    return result


def policies_for_roles(roles):
    return merge_policies(getattr(role, 'field_visibility', None)
                          for role in roles if role.status == 'active')


def policy_pairs(policy):
    return tuple(sorted((code, context, mode) for code, contexts in checked_policy(policy).items()
                        for context, mode in contexts.items()))


def pairs_policy(pairs):
    result = {}
    try:
        for code, context, mode in pairs:
            if context in result.setdefault(code, {}):
                raise FieldVisibilityError('显示权限重复，请重新登录')
            result[code][context] = mode
    except (TypeError, ValueError):
        raise FieldVisibilityError('显示权限需要核对，请重新登录') from None
    return checked_policy(result)


def field_mode(principal, code, context):
    if code not in RULES or context not in RULES[code]['contexts']:
        raise FieldVisibilityError('显示内容或入口尚未登记，不能直接开放')
    policy = pairs_policy(getattr(principal, 'field_visibility', ()))
    if principal.is_super:
        # 超管沿用旧管理入口；证件不会因新增设置自动改成完整号码。
        policy = merge_policies([legacy_policy((), is_super=True), policy])
    return policy.get(code, {}).get(context, 'hidden')


def display_value(value, mode, *, kind='text'):
    if mode not in MODES:
        raise FieldVisibilityError('显示方式无效')
    if value is None or value == '':
        return value
    if mode == 'visible':
        return deepcopy(value)
    if mode == 'masked' and isinstance(value, str):
        if kind in {'identity', 'bank'} and len(value) >= 10:
            return value[:6] + '********' + value[-4:]
        if kind == 'phone' and len(value) >= 7:
            return value[:3] + '****' + value[-4:]
        if kind == 'email' and '@' in value:
            local, domain = value.rsplit('@', 1)
            return local[:1] + '***@' + domain
    return '***'


def require_visible(principal, code, context):
    """更改或审核金额前，先确保办理人能够核对该入口的原内容。"""
    if field_mode(principal, code, context) != 'visible':
        from app.api.deps import Forbidden
        name = RULES[code]['name']
        raise Forbidden(code, f'当前账号不能查看{name}，请由有查看权限的同事核对后处理')


def insurance_personal_view(value, principal):
    """只处理个人参保结果；公司统一政策费率不属于个人基数。"""
    result = deepcopy(value)
    if field_mode(principal, 'insurance:view_base', 'insurance') == 'visible':
        return result
    fields = {'declared_base', 'base_used', 'si_base', 'hf_base', 'si_employee', 'si_employer',
              'hf_employee', 'hf_employer', 'employee_total', 'employer_total'}
    for row in result:
        for key in fields & row.keys():
            row[key] = display_value(row[key], 'hidden')
        if 'items' in row:
            row['items'] = {key: '***' for key in row['items']}
        row['amounts_hidden'] = True
    return result


def piecework_management_view(value, principal):
    """管理入口隐藏金额及可能写有金额的填写内容；本人入口单独校验身份。"""
    result = deepcopy(value)
    if field_mode(principal, 'payroll:view_amount', 'piecework') == 'visible':
        return result
    def hide(row):
        row['amount'] = '***'
        row['reason'] = '***'
        if row.get('review'):
            row['review']['reason'] = '***'
        for line in row.get('lines', []):
            # 项目和来源也是自由填写内容，可能含原金额或计算说明。
            for key in line:
                line[key] = '***'
        row['amounts_hidden'] = True
    if 'items' in result:
        for row in result['items']:
            hide(row)
    else:
        hide(result)
    return result


def payroll_management_view(value, principal):
    """金额、公式和嵌套计算依据一起隐藏；不改变记录、状态或员工范围。"""
    result = deepcopy(value)
    if field_mode(principal, 'payroll:view_amount', 'payroll') == 'visible':
        return result
    financial = {'gross_pay', 'si_employee', 'hf_employee', 'tax', 'net_pay',
                 'final_net_pay', 'total_net', 'total_tax', 'amount', 'formula',
                 'monthly_salary', 'annual_salary', 'monthly_payout_ratio', 'annual_payout_mode', 'absence_payroll_effect',
                 'absence_tax_income_reduction', 'description', 'reason'}
    opaque = {'tax_explanation', 'piecework_explanation', 'salary_rate_explanation', 'annual_explanation', 'parameters', 'ledger'}
    def leaves(item):
        if isinstance(item, dict):
            return {key: leaves(val) for key, val in item.items()}
        if isinstance(item, list):
            return [leaves(val) for val in item]
        return display_value(item, 'hidden')
    def hide(item):
        if isinstance(item, list):
            return [hide(row) for row in item]
        if not isinstance(item, dict):
            return item
        row = {}
        for key, val in item.items():
            if key in opaque:
                row[key] = leaves(val)
            elif key in financial:
                row[key] = display_value(val, 'hidden')
            elif key in {'attendance_message', 'insurance_message'} and val:
                row[key] = '工资依据有变化，请由能查看金额的薪资专员核对后处理'
            else:
                row[key] = hide(val)
        return row
    result = hide(result)
    for row in result if isinstance(result, list) else [result]:
        row['amounts_hidden'] = True
    return result


CONTACT_FIELDS = {'phone', 'email', 'address', 'emergency_contact', 'emergency_phone'}
PERSONAL_DATE_FIELDS = {'hire_date', 'leave_date', 'last_work_date', 'last_pay_date', 'birth_date'}
OTHER_PERSONAL_FIELDS = {'remark', 'previous_employer'}


def personnel_view(value, principal, *, context='personnel'):
    """只返回该入口允许的个人内容，原档案和计算依据保持不变。"""
    result = deepcopy(value)
    dates = field_mode(principal, 'employee:view_dates', context)
    if context == 'organization':
        rows = result['items'] if 'items' in result else [result]
        for row in rows:
            if 'hire_date' in row:
                row['hire_date'] = display_value(row['hire_date'], dates)
        return result
    contact = field_mode(principal, 'employee:view_contact', context)
    identity = field_mode(principal, 'employee:view_identity', context)
    other = field_mode(principal, 'employee:view_other_sensitive', context)
    def hide(row):
        for key in CONTACT_FIELDS & row.keys():
            kind = 'email' if key == 'email' else 'phone' if key in {'phone', 'emergency_phone'} else 'text'
            row[key] = display_value(row[key], contact, kind=kind)
        for key in PERSONAL_DATE_FIELDS & row.keys():
            row[key] = display_value(row[key], dates)
        for key in OTHER_PERSONAL_FIELDS & row.keys():
            row[key] = display_value(row[key], other)
        if 'id_card_masked' in row:
            raw = row['id_card_masked']
            row['id_card_masked'] = (None if identity == 'masked' and raw and len(raw) < 10
                                     else display_value(raw, identity, kind='identity'))
        if isinstance(row.get('tenure'), dict) and dates != 'visible':
            row['tenure'] = {key: '***' for key in row['tenure']}
        if isinstance(row.get('profile'), dict):
            hide(row['profile'])
        for event in row.get('lifecycle', []):
            event['effective_date'] = display_value(event.get('effective_date'), dates)
            if 'last_pay_date' in event:
                event['last_pay_date'] = display_value(event['last_pay_date'], dates)
            event['reason'] = display_value(event.get('reason'), other)
    for row in result.get('items', []) if 'items' in result else [result]:
        hide(row)
    return result


def require_personnel_fields(principal, data):
    """未传的字段保持原值；遮挡符不能当成新资料保存。"""
    from app.api.deps import Forbidden, NotFound
    groups = [(CONTACT_FIELDS, 'employee:view_contact'),
              (PERSONAL_DATE_FIELDS | {'effective_date'}, 'employee:view_dates'),
              ({'id_card'}, 'employee:view_identity'),
              (OTHER_PERSONAL_FIELDS, 'employee:view_other_sensitive')]
    for keys, code in groups:
        if keys & data.keys() and not principal.is_super:
            if field_mode(principal, code, 'personnel') != 'visible':
                raise Forbidden(code, f'当前账号不能完整查看{RULES[code]["name"]}，请保留原内容或交由有权限的同事处理')
    for key, val in data.items():
        if not isinstance(val, str):
            continue
        if val.strip() == '***' or (key in {'id_card', 'phone', 'email', 'emergency_phone'} and '*' in val):
            raise NotFound('不能把遮挡后的内容保存为新资料，请保留原内容，或填写核对后的完整内容')
