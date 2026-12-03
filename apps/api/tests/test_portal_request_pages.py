"""员工申请完整分页、只读保护与本人范围；仅服务器隔离资料。"""
from dataclasses import replace
from uuid import uuid4
import pytest
from sqlalchemy import event, select
from app.main import app
from app.api.deps import get_current_principal
from app.models.approval import FlowInstance
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample
from tests.test_portal_request_permissions import protected_state


async def seed(s):
    result = await s.client.post('/api/v1/my/requests', json=s.body())
    assert result.status_code == 201, result.text
    first = await s.db.get(FlowInstance, result.json()['instance_id'])
    for n in range(125):
        s.db.add(FlowInstance(business_type='leave', business_id='page-'+str(uuid4()),
            template_version_id=first.template_version_id,
            applicant_id=first.applicant_id if n < 122 else first.applicant_id+1000000,
            status='withdrawn', form_snapshot=dict(title=f'合成分页申请{n}'),
            idempotency_key='pages:'+str(uuid4())))
    await s.db.commit()
    return (await s.db.scalars(select(FlowInstance.id).where(
        FlowInstance.applicant_id == first.applicant_id).order_by(FlowInstance.id.desc()))).all()


@pytest.mark.asyncio
async def test_all123_own_requests_reachable_without_other_owners_or_writes(requests_sample):
    s=requests_sample;expected=await seed(s);assert len(expected)==123
    legacy=await s.client.get('/api/v1/my/requests');assert len(legacy.json())==50
    before=await protected_state(s.db);ids=[]
    for page,size in [(1,50),(2,50),(3,23),(4,0)]:
        r=await s.client.get('/api/v1/my/requests/page',params=dict(page=page,page_size=50))
        assert r.status_code==200,r.text
        data=r.json();assert data['total']==123 and data['page']==page and data['page_size']==50
        assert len(data['items'])==size;ids += [x['instance_id'] for x in data['items']]
    assert ids==expected and len(set(ids))==123
    assert await protected_state(s.db)==before


@pytest.mark.asyncio
async def test_empty_requests_page_has_explicit_total(requests_sample):
    r=await requests_sample.client.get('/api/v1/my/requests/page')
    assert r.status_code==200,r.text
    assert r.json()==dict(total=0,page=1,page_size=50,items=[])


@pytest.mark.asyncio
@pytest.mark.parametrize('params',[dict(page=0),dict(page_size=0),dict(page_size=101),dict(page=-1),dict(page=10**30)])
async def test_invalid_page_does_not_read_an_unbounded_list(requests_sample,params):
    r=await requests_sample.client.get('/api/v1/my/requests/page',params=params)
    assert r.status_code==422,r.text


@pytest.mark.asyncio
@pytest.mark.parametrize('permissions,linked',[(frozenset(),True),(frozenset({'payroll:read'}),True),(frozenset({'portal:access'}),False)])
async def test_page_total_and_rows_require_portal_employee(requests_sample,permissions,linked):
    s=requests_sample;await seed(s);before=await protected_state(s.db)
    principal=app.dependency_overrides[get_current_principal]()
    principal=replace(principal,permission_codes=permissions,employee_id=principal.employee_id if linked else None)
    app.dependency_overrides[get_current_principal]=lambda:principal
    r=await s.client.get('/api/v1/my/requests/page')
    assert r.status_code==403,r.text
    assert r.json()['permission']=='portal:access'
    assert await protected_state(s.db)==before


@pytest.mark.asyncio
async def test_nonempty_page_reads_total_and_application_rows_in_one_query(requests_sample):
    s = requests_sample
    expected = await seed(s)
    flow_reads = []

    def observe(connection, cursor, statement, parameters, context, executemany):
        if "from flow_instance" in " ".join(statement.lower().split()):
            flow_reads.append(statement)

    engine = s.db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", observe)
    try:
        r = await s.client.get('/api/v1/my/requests/page', params={'page': 2, 'page_size': 50})
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert r.status_code == 200, r.text
    assert r.json()['total'] == len(expected)
    assert [row['instance_id'] for row in r.json()['items']] == expected[50:100]
    assert len(flow_reads) == 1
