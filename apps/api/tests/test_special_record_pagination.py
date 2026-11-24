"""专项列表超过旧500条上限、筛选及本人范围；仅隔离数据库。"""
from datetime import date
import pytest
from app.models.attendance import AttendanceSpecial
from tests.test_hs01_extension import expanded
from tests.test_hs01_scope import sample

@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['overtime','outing','business_trip','compensatory'])
@pytest.mark.parametrize('scope',['company','self'])
async def test_special_pages_beyond_500_with_same_day_order_and_scope(expanded,kind,scope):
    s=expanded;s.set_scope(scope);day=date(2026,11,20);own=[]
    for i in range(501):
        row=AttendanceSpecial(employee_id=s.people[0].id,special_type=kind,start_date=day,end_date=day,reason=f'合成分页{i:03}')
        s.db.add(row);own.append(row)
    other=AttendanceSpecial(employee_id=s.people[3].id,special_type=kind,start_date=day,end_date=day)
    s.db.add_all([other,AttendanceSpecial(employee_id=s.people[0].id,special_type=kind,start_date=date(2026,12,1),end_date=date(2026,12,1)),AttendanceSpecial(employee_id=s.people[0].id,special_type='outing' if kind!='outing' else 'overtime',start_date=day,end_date=day)])
    await s.db.commit()
    expected=sorted([r.id for r in own],reverse=True)+([other.id] if scope=='company' else []);seen=[]
    params=dict(special_type=kind,start_date=str(day),end_date=str(day),page_size=100)
    for page in range(1,7):
        r=await s.client.get('/api/v1/attendance/special-records',params=dict(params,page=page));assert r.status_code==200,r.text
        data=r.json();assert data['total']==len(expected);ids=[row['id'] for row in data['items']];assert ids==expected[(page-1)*100:page*100];seen+=ids
        if scope=='self':assert all(row['employee_id']==s.people[0].id for row in data['items'])
    assert seen==expected and len(set(seen))==len(expected)
    for filters in [dict(keyword=s.people[0].employee_no),dict(employee_id=s.people[0].id)]:
        r=await s.client.get('/api/v1/attendance/special-records',params=dict(params,**filters));assert r.status_code==200 and r.json()['total']==501
    r=await s.client.get('/api/v1/attendance/special-records',params=dict(params,page=7));assert r.status_code==200 and r.json()==dict(total=len(expected),items=[])
    if scope=='self':
        r=await s.client.get('/api/v1/attendance/special-records',params=dict(params,employee_id=s.people[3].id));assert r.status_code==200 and r.json()==dict(total=0,items=[])

@pytest.mark.asyncio
@pytest.mark.parametrize('invalid',[{'page':0},{'page_size':0},{'page_size':201}])
async def test_special_pagination_rejects_invalid_bounds(expanded,invalid):
    r=await expanded.client.get('/api/v1/attendance/special-records',params=dict(special_type='outing',start_date='2026-11-01',end_date='2026-11-30',**invalid));assert r.status_code==422
