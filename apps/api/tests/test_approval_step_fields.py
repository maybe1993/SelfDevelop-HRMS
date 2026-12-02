import pytest

from app.services.approval_step_fields import (
    check_step_input, field_settings_errors, frozen_step, project_step_row, step_field_catalog,
)
from app.services.permissions import Principal


def node(modes, type_name='approval'):
    return {'id': 'review', 'name': '主管核对', 'type': type_name, 'field_access': {
        key: {'mode': mode, 'required': required} for key, mode, required in modes
    }}


def test_steps_choose_only_fields_of_this_request():
    fields = {f['value']:f for f in step_field_catalog('leave')}
    assert 'start_time' in fields and not fields['days']['editable']
    assert 'new_amount' not in fields and 'expected_salary_version' not in {
        f['value'] for f in step_field_catalog('salary_adjust')}
    assert not field_settings_errors('leave', {'nodes': [node([('note','editable',True)])]})
    for invalid in (node([('days','editable',False)]), node([('new_amount','readonly',False)]),
                    node([('note','hidden',True)]), node([('note','editable',True)],'cc_or')):
        assert field_settings_errors('leave', {'nodes':[invalid]})


def test_step_limits_visible_content_even_for_admin_and_keeps_required_readonly():
    principal = Principal(user_id=1, username="admin-test", employee_id=None, is_super=True)
    step = node([('new_amount','readonly',True), ('note','editable',True)])
    row = {'business_type':'salary_adjust','form':{'new_amount':'0','note':'原说明','salary_kind':'annual'}}
    view = project_step_row(row, step, principal)
    assert view['form'] == {'new_amount':'0','note':'原说明'}
    check_step_input('salary_adjust', step, principal, row['form'], {'note':'补充资料'})
    with pytest.raises(ValueError, match='不能修改'):
        check_step_input('salary_adjust', step, principal, row['form'], {'new_amount':'500'})
    with pytest.raises(ValueError, match='必填'):
        check_step_input('salary_adjust', step, principal, row['form'], {'note':' '})
    assert row['form']['note']=='原说明'


def test_config_cannot_grant_hidden_salary_or_proof_access():
    principal = Principal(user_id=1, username="employee-test", employee_id=None)
    step = node([('new_amount','editable',False)])
    row = {'business_type':'salary_adjust','form':{'new_amount':'不显示'}}
    assert project_step_row(row, step, principal)['field_access']=={}
    assert project_step_row(row, step, principal)['form']=={}
    missing = frozen_step({'nodes': [step]}, '找不到的步骤')
    assert 'proof' not in project_step_row({'business_type':'leave','form':{},'proof':{}}, missing, principal)


@pytest.mark.parametrize('key', ['start_date','start_time','end_date','end_time'])
def test_only_submitter_can_correct_leave_period_after_rejection(key):
    principal = Principal(user_id=1, username='admin-test', employee_id=None, is_super=True)
    step = node([(key, 'editable', True)])
    assert any('提交人' in msg for msg in field_settings_errors('leave', {'nodes': [step]}))
    view = project_step_row({'business_type':'leave','form':{key:'原值'}}, step, principal)
    assert view['field_access'][key] == {'mode':'readonly','required':True}
    with pytest.raises(ValueError, match='不能修改'):
        check_step_input('leave', step, principal, {key:'原值'}, {key:'改动后'})


@pytest.mark.parametrize('kind,key', [('overtime','hours'), ('salary_adjust','new_amount'),
                                     ('contract','remark'), ('contract','contract_no'), ('leave','leave_type')])
def test_business_fields_cannot_be_changed_by_reviewers(kind, key):
    principal = Principal(user_id=1, username='admin-test', employee_id=None, is_super=True)
    step = node([(key, 'editable', False)])
    assert field_settings_errors(kind, {'nodes':[step]})
    with pytest.raises(ValueError, match='不能修改'):
        check_step_input(kind, step, principal, {key:'原值'}, {key:'新值'})


def test_original_request_note_cannot_fulfil_required_step_supplement():
    principal = Principal(user_id=1, username='reviewer', employee_id=None, is_super=True)
    step = node([('note', 'editable', True)])
    with pytest.raises(ValueError, match='必填'):
        check_step_input('leave', step, principal, {'note':'原来的请假原因'}, {})
    check_step_input('leave', step, principal, {'note':'原来的请假原因'}, {'note':'本步已核对'})
