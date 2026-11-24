"""请假分页在同日多条时按唯一编号稳定排序；仅使用隔离库。"""
from datetime import date
from decimal import Decimal
import pytest
from app.models.attendance import LeaveRecord
from tests.test_hs01_extension import expanded
from tests.test_hs01_scope import sample

@pytest.mark.asyncio
@pytest.mark.parametrize('scope',['company','self'])
async def test_same_day_leave_pagination_is_stable_and_scoped(expanded,scope):
    s=expanded;s.set_scope(scope);day=date(2026,11,20);own=[]
    for _ in range(101):
        row=LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=day,end_date=day,leave_days=Decimal('1'),status='approved');s.db.add(row);own.append(row)
    other=LeaveRecord(employee_id=s.people[3].id,leave_type='personal',start_date=day,end_date=day,leave_days=Decimal('1'),status='approved');s.db.add(other);await s.db.commit()
    expected=sorted([r.id for r in own]+([other.id] if scope=='company' else []),reverse=True);seen=[]
    for page in (1,2):
        response=await s.client.get('/api/v1/attendance/leaves',params=dict(start_date=str(day),end_date=str(day),page=page,page_size=100));assert response.status_code==200,response.text
        data=response.json();assert data['total']==len(expected);ids=[r['id'] for r in data['items']];assert ids==expected[(page-1)*100:page*100];seen.extend(ids)
        if scope=='self':assert all(r['employee_id']==s.people[0].id for r in data['items'])
    assert seen==expected and len(set(seen))==len(expected)
