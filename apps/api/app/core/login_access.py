"""登录有效性由数据库版本和Redis会话共同确认，失败时不放行业务请求。"""
from fastapi import Request
from sqlalchemy import select, update
from redis.exceptions import RedisError
from app.core.cache import get_redis
from app.core.config import get_settings
from app.core.session import load_session, is_session_expired, invalidate_sessions_for_users
from app.core.logging import get_logger
from app.models.system import Employee, User

logger=get_logger('hrms.login_access')

class LoginAccessError(Exception):
    def __init__(self,code='UNAUTHENTICATED',message='登录状态已失效，请重新登录',status=401):
        self.code,self.message,self.status=code,message,status

async def current_login(request: Request,db,*,allow_password_change=False,lock=False):
    sid=request.cookies.get('session_id')
    if not sid:raise LoginAccessError()
    sess=await load_session(get_redis(),sid)
    if (not isinstance(sess, dict) or type(sess.get('user_id')) is not int
            or type(sess.get('session_version')) is not int
            or not isinstance(sess.get('issued_at'), str)
            or is_session_expired(sess['issued_at'],get_settings().SESSION_ABSOLUTE_TTL)):
        raise LoginAccessError()
    query=select(User).where(User.id==sess['user_id']).execution_options(populate_existing=True)
    pay_date=None
    if lock:
        user=(await db.execute(query.with_for_update())).scalar_one_or_none()
    else:
        row=(await db.execute(query.add_columns(Employee.id, Employee.last_pay_date)
                              .outerjoin(Employee, Employee.id == User.employee_id))).one_or_none()
        user,employee_id,pay_date=row if row is not None else (None,None,None)
    if lock:
        # 等账号行锁期间可能已经退出或过期，不能继续采用等待前读到的登录。
        latest=await load_session(get_redis(),sid)
        if latest!=sess or is_session_expired(sess['issued_at'],get_settings().SESSION_ABSOLUTE_TTL):
            raise LoginAccessError()
    if user is None or user.status!='active' or sess.get('session_version')!=user.session_version:
        raise LoginAccessError()
    from app.services.employment_cutoffs import account_expired_after_pay_date, login_account_expired
    expired = await login_account_expired(db,user) if lock else account_expired_after_pay_date(pay_date)
    if expired:
        raise LoginAccessError(message='原账号使用期已结束，请联系HR核对')
    if user.must_change_password and not allow_password_change:
        raise LoginAccessError('PASSWORD_CHANGE_REQUIRED','请先修改初始密码，再使用其他功能',403)
    from app.services.field_visibility import checked_policy, FieldVisibilityError
    try:checked_policy(sess.get('field_visibility', {}))
    except FieldVisibilityError:
        raise LoginAccessError('FIELD_VISIBILITY_INVALID', '显示权限需要核对，请重新登录或联系系统管理员') from None
    if not lock and employee_id is not None:
        request.state.login_employee = (user.id, user.session_version, employee_id)
    return sess,user

async def bump_session_versions(db,user_ids):
    ids=set(user_ids)
    if ids:
        await db.execute(update(User).where(User.id.in_(ids)).values(session_version=User.session_version+1))

async def clean_user_sessions(redis,user_ids):
    try:return await invalidate_sessions_for_users(redis,user_ids)
    except RedisError:
        # 版本已在同一数据库事务中失效；清理失败不能让旧会话恢复权限。
        logger.warning('旧登录缓存清理暂不可用，数据库登录版本已更新')
        return 0
