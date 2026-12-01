"""公司级方案的角色功能和人员范围；合法请求拒绝后全库合成资料保持。"""
import pytest
from sqlalchemy import text
from tests.test_hs01_scope import sample
from app.api.attendance_settings import PublicOutingPreviewIn
from app.api.public_outing_versions import PreviewIn as OutingPreviewIn, MinuteTrialIn
from app.api.exempt_versions import PreviewIn as ExemptPreviewIn
from app.api.outing_execution import OverlapIn
from app.api.overtime_cap_preview import PreviewIn as CapPreviewIn

ROOT = '/api/v1/attendance'
LISTS = [
    '/settings/day-policies', '/rule-versions',
    '/settings/overlap-versions', '/settings/edit-window-versions',
    '/settings/weekly-warning-versions', '/settings/period-warning-versions',
    '/settings/calendar-restriction-versions', '/settings/overtime-cap-versions',
    '/public-outing-rule-versions', '/exempt-review-versions',
    '/outing-execution', '/trip-execution', '/exempt-execution', '/public-attendance',
]


async def fingerprint(db):
    rows = await db.execute(text("""SELECT tablename, md5(COALESCE((xpath('/table/row',
      query_to_xml(format('SELECT to_jsonb(t)::text FROM %I t ORDER BY to_jsonb(t)::text',tablename),
        true,false,'')))::text,'')) FROM pg_tables
      WHERE schemaname='public' ORDER BY tablename"""))
    return rows.all()


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,write,expected', [
    ('dept', True, 404), ('self', True, 404), ('company', False, 403), (None, True, 404),
])
async def test_company_scheme_lists_and_valid_previews_require_function_and_company_scope(sample,scope,write,expected):
    s = sample
    permissions = frozenset({'attendance:read', 'attendance:overtime_rule_manage','attendance:write', 'attendance:calculate'} if write else {'attendance:read'})
    s.set_scope(scope, permissions=permissions)
    common = dict(employee_ids=[s.people[0].id], start_date='2026-11-01', end_date='2026-11-30')
    checksum = 'a' * 64
    v = dict(rule_version_id=1, expected_rule_digest=checksum, day_version_id=1, expected_day_digest=checksum, **common)
    # 构造合法模型，避免把格式错误422误算成权限保护。
    previews = [
        ('/settings/public-outing-preview', PublicOutingPreviewIn(source_id=1,version_id=1,expected_digest=checksum,**common)),
        ('/public-outing-rule-versions/preview', OutingPreviewIn(**v)),
        ('/public-outing-rule-versions/trip-preview', OutingPreviewIn(**v)),
        ('/public-outing-rule-versions/minute-trial', MinuteTrialIn(business_type='outing',**v)),
        ('/exempt-review-versions/full-preview', ExemptPreviewIn(version_id=1,expected_digest=checksum,day_version_id=1,expected_day_digest=checksum,**common)),
        ('/outing-execution/punch-overlap-preview', OverlapIn(version_id=1,expected_digest=checksum,expected_event_id=1,**common)),
        ('/settings/overtime-cap-preview', CapPreviewIn(source_id=1,period_id=1,**common)),
    ]
    before = await fingerprint(s.db)
    for path in LISTS:
        response = await s.client.get(ROOT+path)
        assert response.status_code == expected, (path,response.status_code,response.text)
    for path, payload in previews:
        response = await s.client.post(ROOT+path, json=payload.model_dump(mode='json'))
        assert response.status_code == expected, (path,response.status_code,response.text)
    # 通用说明仍允许读取，管理能力不能因具有部分员工范围而变为true。
    catalog = await s.client.get(ROOT+'/settings/day-policies/catalog')
    assert catalog.status_code == 200
    assert catalog.json()['can_manage'] is False and catalog.json()['can_publish'] is False
    assert await fingerprint(s.db) == before
