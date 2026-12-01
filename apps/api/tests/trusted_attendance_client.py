"""仅供旧 sample 身份矩阵使用；真实 Cookie 客户端不得安装此适配。"""
from types import FunctionType
import re
from uuid import uuid4

from httpx import Headers, URL

from app.api.deps import get_current_principal
from app.core.login_access import current_login as real_current_login
from app.main import app


HEADER = 'X-HRMS-Trusted-Attendance-Test'
TARGETS = {
    ('POST', '/api/v1/attendance/schedule/assign'),
    ('POST', '/api/v1/attendance/schedule/cycle'),
    ('DELETE', '/api/v1/attendance/schedule'),
    ('POST', '/api/v1/attendance/monthly-report/generate'),
    ('POST', '/api/v1/attendance/calculate'),
}
P2_FIXED_TARGETS = {('POST', '/api/v1/attendance/shifts')}
P2_TARGET_PATTERNS = (
    ('PUT', re.compile(r'/api/v1/attendance/shifts/[1-9][0-9]*')),
    ('DELETE', re.compile(r'/api/v1/attendance/shifts/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/attendance/shifts/[1-9][0-9]*/enable')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/calendars/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/makeup-rules/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/periods/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/attendance/settings/periods/[1-9][0-9]*/lock')),
    ('POST', re.compile(r'/api/v1/attendance/settings/periods/[1-9][0-9]*/unlock')),
)
CANCELLATION_TARGET_PATTERNS = (
    ('POST', re.compile(r'/api/v1/attendance/punch-records/[1-9][0-9]*/revoke-makeup')),
    ('POST', re.compile(r'/api/v1/attendance/overtime-records/[1-9][0-9]*/cancel')),
    ('POST', re.compile(r'/api/v1/attendance/public-outing-records/[1-9][0-9]*/cancel')),
)
SIX_SETTINGS_FIXED_TARGETS = {
    ('POST', '/api/v1/attendance/settings/calendars'),
    ('POST', '/api/v1/attendance/settings/groups'),
}
SIX_SETTINGS_TARGET_PATTERNS = (
    ('PUT', re.compile(r'/api/v1/attendance/settings/punch-methods/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/groups/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/exempts/[1-9][0-9]*')),
    ('DELETE', re.compile(r'/api/v1/attendance/settings/exempts/[1-9][0-9]*')),
)
NINE_SETTINGS_FIXED_TARGETS = {
    ('POST', '/api/v1/attendance/settings/makeup-rules'),
    ('POST', '/api/v1/attendance/settings/periods'),
    ('POST', '/api/v1/attendance/settings/outing-rules'),
    ('POST', '/api/v1/attendance/settings/exempts'),
}
NINE_SETTINGS_TARGET_PATTERNS = (
    ('PUT', re.compile(r'/api/v1/attendance/settings/outing-rules/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/alert-rules/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/compliances/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/settings/comprehensive-hours/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/attendance/settings/comprehensive-hours/[1-9][0-9]*/enable')),
)
FOUR_SETTINGS_FIXED_TARGETS = {
    ('POST', '/api/v1/attendance/settings/punch-methods'),
    ('POST', '/api/v1/attendance/settings/alert-rules'),
    ('POST', '/api/v1/attendance/settings/compliances'),
    ('POST', '/api/v1/attendance/settings/comprehensive-hours'),
}
LEAVE_OVERTIME_FIXED_TARGETS = {
    ('POST', '/api/v1/attendance/leaves'),
    ('POST', '/api/v1/attendance/leave-types'),
    ('POST', '/api/v1/attendance/leave-quotas/grant'),
    ('POST', '/api/v1/attendance/leave-quotas/calculate-annual'),
    ('POST', '/api/v1/attendance/overtime-rules'),
    ('POST', '/api/v1/attendance/rule-versions'),
    ('POST', '/api/v1/attendance/settings/overtime-cap-versions'),
}
LEAVE_OVERTIME_TARGET_PATTERNS = (
    ('PATCH', re.compile(r'/api/v1/attendance/leaves/[1-9][0-9]*')),
    ('PUT', re.compile(r'/api/v1/attendance/leave-types/[1-9][0-9]*')),
    ('DELETE', re.compile(r'/api/v1/attendance/leave-types/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/attendance/leave-quotas/[1-9][0-9]*/review')),
    ('PUT', re.compile(r'/api/v1/attendance/overtime-rules/[1-9][0-9]*')),
    ('DELETE', re.compile(r'/api/v1/attendance/overtime-rules/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/attendance/overtime-rules/[1-9][0-9]*/enable')),
    ('POST', re.compile(r'/api/v1/attendance/rule-versions/[1-9][0-9]*/execution/(?:enabled|stopped)')),
    ('POST', re.compile(r'/api/v1/attendance/settings/overtime-cap-versions/[1-9][0-9]*/action')),
)
PAYROLL_MANAGEMENT_FIXED_TARGETS = {('POST', '/api/v1/payroll/schemes')}
PAYROLL_MANAGEMENT_TARGET_PATTERNS = (
    ('POST', re.compile(r'/api/v1/payroll/schemes/[1-9][0-9]*/publish')),
    ('POST', re.compile(r'/api/v1/payroll/schemes/[1-9][0-9]*/unpublish')),
    ('POST', re.compile(r'/api/v1/payroll/schemes/[1-9][0-9]*/items')),
    ('PUT', re.compile(r'/api/v1/payroll/schemes/[1-9][0-9]*/items/[1-9][0-9]*')),
    ('DELETE', re.compile(r'/api/v1/payroll/schemes/[1-9][0-9]*/items/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/payroll/details/[1-9][0-9]*/payslip')),
    ('POST', re.compile(r'/api/v1/payroll/tasks/[1-9][0-9]*/issue-payslips')),
)
DAY_PERIOD_HOLIDAY_FIXED_TARGETS = {
    ('POST', '/api/v1/attendance/settings/day-policies'),
    ('POST', '/api/v1/attendance/settings/period-locks'),
    ('POST', '/api/v1/attendance/holidays'),
}
DAY_PERIOD_HOLIDAY_TARGET_PATTERNS = (
    ('POST', re.compile(r'/api/v1/attendance/settings/day-policies/[1-9][0-9]*/(?:enabled|stopped)')),
    ('POST', re.compile(r'/api/v1/attendance/settings/period-locks/[1-9][0-9]*/unlock')),
)

RBAC_MANAGEMENT_FIXED_TARGETS = {
    ('POST', '/api/v1/rbac/roles'),
    ('POST', '/api/v1/rbac/users'),
    ('POST', '/api/v1/rbac/users/match-employees'),
}
RBAC_MANAGEMENT_TARGET_PATTERNS = (
    ('PATCH', re.compile(r'/api/v1/rbac/roles/[1-9][0-9]*')),
    ('POST', re.compile(r'/api/v1/rbac/roles/[1-9][0-9]*/permissions')),
    ('PATCH', re.compile(r'/api/v1/rbac/users/[1-9][0-9]*')),
)


def _rbac_management_target(identity):
    method, path = identity
    return (identity in RBAC_MANAGEMENT_FIXED_TARGETS or any(method == expected and pattern.fullmatch(path)
            for expected, pattern in RBAC_MANAGEMENT_TARGET_PATTERNS))


PAYROLL_TAX_FIXED_TARGETS = {
    ('POST', '/api/v1/payroll/tax/policies'),
    ('POST', '/api/v1/payroll/tax/inputs'),
}


BROWSER_IMPORT_FIXED_TARGETS = {('POST', '/api/v1/attendance/import/punches')}

SCHEDULE_NAMED_FIXED_TARGETS = {('POST', '/api/v1/attendance/settings/weekly-warning-versions'), ('POST', '/api/v1/attendance/settings/edit-window-versions'), ('POST', '/api/v1/attendance/settings/calendar-restriction-versions'), ('POST', '/api/v1/attendance/settings/period-warning-versions'), ('POST', '/api/v1/attendance/settings/overlap-versions')}
SCHEDULE_NAMED_TARGET_PATTERNS = (
    ('POST', re.compile(r'/api/v1/attendance/settings/calendar-restriction-versions/[1-9][0-9]*/action')),
    ('POST', re.compile(r'/api/v1/attendance/settings/edit-window-versions/[1-9][0-9]*/action')),
    ('POST', re.compile(r'/api/v1/attendance/settings/overlap-versions/[1-9][0-9]*/action')),
    ('POST', re.compile(r'/api/v1/attendance/settings/period-warning-versions/[1-9][0-9]*/action')),
    ('POST', re.compile(r'/api/v1/attendance/settings/weekly-warning-versions/[1-9][0-9]*/action')),
)
PUBLIC_NAMED_FIXED_TARGETS = {
    ('POST', '/api/v1/attendance/public-outing-rule-versions'),
    ('POST', '/api/v1/attendance/exempt-review-versions'),
    ('POST', '/api/v1/attendance/outing-execution'),
    ('POST', '/api/v1/attendance/trip-execution'),
    ('POST', '/api/v1/attendance/exempt-execution'),
    ('POST', '/api/v1/attendance/public-attendance'),
}
PUBLIC_NAMED_TARGET_PATTERNS = (
    ('POST', re.compile(r'/api/v1/attendance/outing-execution/[1-9][0-9]*/actions')),
    ('POST', re.compile(r'/api/v1/attendance/trip-execution/[1-9][0-9]*/actions')),
    ('POST', re.compile(r'/api/v1/attendance/exempt-execution/[1-9][0-9]*/actions')),
    ('POST', re.compile(r'/api/v1/attendance/public-attendance/[1-9][0-9]*/actions')),
)


def _public_named_target(identity):
    method, path = identity
    return identity in PUBLIC_NAMED_FIXED_TARGETS or any(method == expected and pattern.fullmatch(path)
        for expected, pattern in PUBLIC_NAMED_TARGET_PATTERNS)


def _supported_target(identity):
    method, path = identity
    return (identity in TARGETS or identity in P2_FIXED_TARGETS or identity in SIX_SETTINGS_FIXED_TARGETS
            or identity in NINE_SETTINGS_FIXED_TARGETS
            or identity in FOUR_SETTINGS_FIXED_TARGETS
            or identity in LEAVE_OVERTIME_FIXED_TARGETS
            or identity in PAYROLL_MANAGEMENT_FIXED_TARGETS
            or identity in DAY_PERIOD_HOLIDAY_FIXED_TARGETS
            or identity in SCHEDULE_NAMED_FIXED_TARGETS
            or _rbac_management_target(identity)
            or any(method == expected and pattern.fullmatch(path)
                   for expected, pattern in P2_TARGET_PATTERNS + CANCELLATION_TARGET_PATTERNS + SIX_SETTINGS_TARGET_PATTERNS + NINE_SETTINGS_TARGET_PATTERNS + LEAVE_OVERTIME_TARGET_PATTERNS + PAYROLL_MANAGEMENT_TARGET_PATTERNS + DAY_PERIOD_HOLIDAY_TARGET_PATTERNS + SCHEDULE_NAMED_TARGET_PATTERNS))


def _supported_request_target(identity):
    return (_supported_target(identity) or identity in PAYROLL_TAX_FIXED_TARGETS
            or _public_named_target(identity) or identity in BROWSER_IMPORT_FIXED_TARGETS)


def register_trusted_override(client, override):
    """仅登记此旧客户端所属夹具明确创建的函数，不扫描当前任意身份。"""
    registered = getattr(client, '_hrms_trusted_attendance_overrides', None)
    if registered is None or not isinstance(override, FunctionType):
        raise ValueError('只能为已安装的旧模拟客户端登记明确的身份函数')
    registered.add(override)


def install_trusted_attendance_requests(client, monkeypatch):
    """并发请求独立持有标记；仅接受夹具逐一明确登记的身份闭包。"""
    from app.api import attendance, attendance_schedule, attendance_settings, payroll, payroll_tax, rbac, rule_versions, scheduling

    live = {}
    registered = set()
    monkeypatch.setattr(client, '_hrms_trusted_attendance_overrides', registered, raising=False)
    original_request = client.request
    original_close = client.aclose

    async def dispatch(request, db, **kwargs):
        identity = (request.method.upper(), request.url.path)
        token = request.headers.get(HEADER)
        if (_supported_target(identity) and not _rbac_management_target(identity)
                and 'session_id' not in request.cookies
                and live.get(token) == identity
                and any(app.dependency_overrides.get(get_current_principal) is fn for fn in registered)):
            return None
        # 永远委托核心原函数，不把另一个请求的临时替代当作原认证。
        return await real_current_login(request, db, **kwargs)

    async def rbac_dispatch(request, db, **kwargs):
        identity = (request.method.upper(), request.url.path)
        token = request.headers.get(HEADER)
        if (_rbac_management_target(identity) and 'session_id' not in request.cookies
                and live.get(token) == identity
                and any(app.dependency_overrides.get(get_current_principal) is fn for fn in registered)):
            return None
        return await real_current_login(request, db, **kwargs)

    async def dispatch_payroll_tax(request, db, **kwargs):
        identity = (request.method.upper(), request.url.path)
        token = request.headers.get(HEADER)
        if (identity in PAYROLL_TAX_FIXED_TARGETS and 'session_id' not in request.cookies
                and live.get(token) == identity
                and any(app.dependency_overrides.get(get_current_principal) is fn for fn in registered)):
            return None
        return await real_current_login(request, db, **kwargs)

    async def dispatch_rule_versions(request, db, **kwargs):
        identity = (request.method.upper(), request.url.path)
        if not _public_named_target(identity):
            return await dispatch(request, db, **kwargs)
        token = request.headers.get(HEADER)
        if ('session_id' not in request.cookies and live.get(token) == identity
                and any(app.dependency_overrides.get(get_current_principal) is fn for fn in registered)):
            return None
        return await real_current_login(request, db, **kwargs)


    async def dispatch_browser_import(request, db, **kwargs):
        identity = (request.method.upper(), request.url.path)
        token = request.headers.get(HEADER)
        if (identity in BROWSER_IMPORT_FIXED_TARGETS and 'session_id' not in request.cookies
                and live.get(token) == identity
                and any(app.dependency_overrides.get(get_current_principal) is fn for fn in registered)):
            return None
        return await real_current_login(request, db, **kwargs)


    monkeypatch.setattr(attendance, 'current_login', dispatch_browser_import, raising=False)
    monkeypatch.setattr(attendance_schedule, 'current_login', dispatch, raising=False)
    monkeypatch.setattr(attendance_settings, 'current_login', dispatch, raising=False)
    monkeypatch.setattr(scheduling, 'current_login', dispatch, raising=False)
    monkeypatch.setattr(rule_versions, 'current_login', dispatch_rule_versions, raising=False)
    monkeypatch.setattr(payroll, 'current_login', dispatch, raising=False)
    monkeypatch.setattr(rbac, 'current_login', rbac_dispatch, raising=False)
    monkeypatch.setattr(payroll_tax, 'current_login', dispatch_payroll_tax, raising=False)

    async def request(method, url, **kwargs):
        identity = (method.upper(), URL(str(url)).path)
        if (not _supported_request_target(identity)
                or not any(app.dependency_overrides.get(get_current_principal) is fn for fn in registered)):
            return await original_request(method, url, **kwargs)
        token = uuid4().hex
        headers = Headers(kwargs.get('headers'))
        headers[HEADER] = token
        kwargs['headers'] = headers
        live[token] = identity
        try:
            return await original_request(method, url, **kwargs)
        finally:
            live.pop(token, None)

    async def close():
        try:
            return await original_close()
        finally:
            live.clear()
            registered.clear()

    monkeypatch.setattr(client, 'request', request)
    monkeypatch.setattr(client, 'aclose', close)
