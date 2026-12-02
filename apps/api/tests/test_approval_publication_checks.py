"""核对审批流程的分支、会签人数以及发布当天的指定账号。"""
from copy import deepcopy
import pytest
from app.services.approval_template import validate_definition
from tests.rbac_client import patch_role, patch_user
from tests.test_flow_management_waiting_access import flow_writer, definition
from tests.test_hs02_sessions import accounts


def condition(branches):
    return {'nodes': [
        {'id':'choose', 'type':'condition','name':'审批条件','condition':{'expr':'days > 3'},'branches':branches},
        {'id':'next','type':'approval','name':'主管审核','approver_rule':{'type':'direct_manager'}},
        {'id':'end','type':'end','name':'结束'}]}


@pytest.mark.parametrize('parallel', [False, True])
def test_conditional_flow_with_multiple_cases_and_empty_fallback(parallel):
    draft = condition({'parallel':parallel, 'cases':[{'expr':'days >= 3','targets':['next']},
        {'expr':'days >= 1','targets':[]}], 'else':['end']})
    original = deepcopy(draft)
    assert not validate_definition(draft) and draft == original
    assert not validate_definition(condition({'true':['next'], 'false':[]}))


@pytest.mark.parametrize('branches,notice', [
    ({'cases':[], 'else':['next']}, '至少填写一个分支条件'),
    ({'cases':[{'expr':'days > 0','targets':42}]}, '重新选择后续步骤'),
    ({'cases':[{'expr':True,'targets':['next']}]}, '填写判断条件'),
    ({'true':[None]}, '不存在的节点'),
    ({'true':['choose']}, '后面的步骤'),
    ({'cases':[{'expr':'true','targets':[]}],'true':['next']}, '混用'),
    ({'cases':[{'expr':'true','targets':['ghost']}]}, '不存在的节点'),
    ({'cases':[{'expr':'true','targets':[]}],'parallel':'false'}, '是否一起办理'),
])
def test_invalid_conditions_explain_what_to_fix(branches,notice):
    assert any(notice in e for e in validate_definition(condition(branches)))


@pytest.mark.parametrize('people,needed,notice', [
    ([7,'7'],2,'重复'), ([7],2,'只选了 1 名'), ([True],1,'人员名单'), ([7],True,'同意人数')])
def test_count_requires_enough_distinct_people(people,needed,notice):
    draft=definition(7)
    step=draft['nodes'][0]
    step.update(need_all_or='count',min_approvals=needed)
    step['approver_rule']['user_ids']=people
    assert any(notice in e for e in validate_definition(draft))
    step['approver_rule']['user_ids']=['7',8]
    step['min_approvals']=2
    assert not validate_definition(draft)


@pytest.mark.asyncio
async def test_publish_checks_current_accounts_and_read_only_role_sees_frozen_flow(flow_writer):
    s=flow_writer
    url=f'/api/v1/flow/templates/{s.flow_templates[0]}'
    draft=definition(s.uid)
    draft['nodes'][0].update(need_all_or='count', min_approvals=2)
    draft['nodes'][0]['approver_rule']['user_ids']=[s.uid,s.aid]
    assert (await s.admin.put(url,json={'definition':draft})).status_code==200
    check = await s.admin.post(url+'/validate')
    assert check.status_code == 200
    saved = (await s.admin.get(url)).json()
    assert check.json() == {'ok': True, 'errors': [], 'draft_token': saved['draft_token']}
    assert (await patch_user(s.admin,s.uid,{'status':'disabled'})).status_code==200
    before = (await s.admin.get(url)).json()
    check = await s.admin.post(url+'/validate')
    assert check.status_code==200 and not check.json()['ok'] and '账号已停用或不存在' in check.json()['errors'][0]
    rejected=await s.admin.post(url+'/publish',json={})
    assert rejected.status_code==404 and '账号已停用或不存在' in rejected.json()['message']
    assert (await s.admin.get(url)).json()==before
    assert (await patch_user(s.admin,s.uid,{'status':'active'})).status_code==200
    assert (await s.admin.post(url+'/publish',json={})).status_code==200

    assert (await patch_role(s.admin,s.rid,{'permission_codes':['flow:read']})).status_code==200
    reader,login=await s.login()
    assert login.status_code==200
    listed=await reader.get('/api/v1/flow/templates')
    assert listed.status_code==200 and any(row['id']==s.flow_templates[0] for row in listed.json())
    frozen=(await reader.get(url)).json()
    assert frozen['definition']==draft and frozen['status']=='published'
    assert (await reader.put(url,json={'name':'只读不能保存'})).status_code==403
    assert (await reader.post(url+'/publish',json={})).status_code==403
    assert (await reader.get(url)).json()==frozen
