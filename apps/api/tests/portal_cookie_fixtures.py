"""只为明确传入的已有隔离User准备正常登录；不推测闭包身份、不伪造会话。"""
import secrets

from sqlalchemy import select

from app.core.security import hash_password
from app.models.system import User


async def login_existing_portal_user(s, user, *, actor_id, employee_id):
    assert isinstance(user, User) and type(actor_id) is int
    await s.db.flush()
    # 前面的预期拒绝会使旧ORM属性过期；先按明确ID异步回读，再核对同一对象与关联。
    # 不能在异步回读前访问user.employee_id/status，引发MissingGreenlet。
    stored = await s.db.scalar(select(User).where(User.id == actor_id)
                              .execution_options(populate_existing=True))
    assert stored is user and stored.employee_id == employee_id
    assert user.id == actor_id
    assert user.employee_id == employee_id and user.status == 'active'
    passwords = getattr(s, '_portal_fixture_passwords', None)
    if passwords is None:
        passwords = {}
        s._portal_fixture_passwords = passwords
    if actor_id not in passwords:
        passwords[actor_id] = secrets.token_hex(12)
        stored.password_hash = hash_password(passwords[actor_id])
        stored.must_change_password = False
        await s.db.flush()
    # 旧sample本来使用https且Origin相同；不修改全局安全设置或降级Cookie。
    assert s.client.base_url.scheme == 'https'
    assert s.client.headers.get('Origin') == str(s.client.base_url).rstrip('/')
    response = await s.client.post('/api/v1/auth/login', json={
        'username': stored.username, 'password': passwords[actor_id]})
    assert response.status_code == 200, '已有测试账号应通过正常登录接口登录'
    sid = s.client.cookies.get('session_id')
    csrf = s.client.cookies.get('csrf_token')
    assert sid and csrf
    # basis等包装夹具与原sample共用此列表，不能换成只留在包装对象上的新列表。
    if not hasattr(s, 'session_ids'):
        s.session_ids = []
    s.session_ids.append(sid)
    s.client.headers['X-CSRF-Token'] = csrf
    response = await s.client.get('/api/v1/auth/me')
    assert response.status_code == 200
    actual = response.json()
    assert actual['user_id'] == actor_id and actual['employee_id'] == employee_id
    assert actual['must_change_password'] is False
    assert await s.redis.exists('session:' + sid)
    s._portal_fixture_cookie_actor = actor_id
