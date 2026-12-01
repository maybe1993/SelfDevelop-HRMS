"""最后计薪日次日停用原账号；不删除账号或历史，不自动恢复返聘账号。"""
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from app.models.system import Employee, User
from app.services import employment_cutoffs


async def disable_due_accounts(db, *, limit=100, after_user_id=0):
    """来源闸→员工→账号NOWAIT；忙账号留下一轮，不与人事/角色更新反向等待。

    不commit，不提前清Redis。调用方提交后再清旧登录；数据库版本始终是有效性依据。
    """
    if type(limit) is not int or not 1 <= limit <= 1000 or type(after_user_id) is not int or after_user_id < 0:
        raise ValueError('每批账号数量或起始编号无效')
    today = employment_cutoffs.shanghai_today()
    def candidates():
        return select(User.id, User.employee_id).join(Employee, Employee.id == User.employee_id).where(
            User.id > after_user_id, User.status == 'active', Employee.last_pay_date < today).order_by(User.id).limit(limit)
    initial = (await db.execute(candidates())).all()
    if not initial:
        return dict(examined=0, disabled_ids=[], busy_skipped=0, next_user_id=after_user_id)
    from app.services.attendance_freshness import lock_sources, lock_employees
    await lock_sources(db)
    rows = (await db.execute(candidates())).all()
    people = {p.id:p for p in await lock_employees(db, [row.employee_id for row in rows])}
    disabled, busy = [], 0
    for candidate in rows:
        try:
            async with db.begin_nested():
                # 只在成功取得本次账号锁后读关联和截止日；55P03只回撤该保存点。
                await db.execute(text('LOCK TABLE "app_user" IN ROW SHARE MODE NOWAIT'))
                user = await db.scalar(select(User).where(User.id == candidate.id)
                    .with_for_update(nowait=True).execution_options(populate_existing=True))
                person = people.get(user.employee_id) if user is not None else None
                if (user is None or user.status != 'active' or person is None
                        or user.employee_id != candidate.employee_id or not employment_cutoffs.account_expired(person, today=today)):
                    continue
                user.status = 'disabled'
                user.session_version += 1
                await db.flush()
                disabled.append(user.id)
        except DBAPIError as exc:
            if getattr(exc.orig, 'sqlstate', None) != '55P03':
                raise
            busy += 1
    return dict(examined=len(rows), disabled_ids=disabled, busy_skipped=busy,
                next_user_id=max([row.id for row in rows], default=after_user_id))


async def process_due_accounts(*, factory=None):
    """真正后台入口；每批提交后作废登录，重复执行不反复增版本。"""
    from app.core.db import get_sessionmaker
    from app.core.cache import get_redis
    from app.core.login_access import clean_user_sessions
    factory = factory or get_sessionmaker()
    async with factory() as db:
        ready = await db.scalar(text("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='employee' AND column_name='last_pay_date')"))
        if not ready:
            return dict(examined=0, disabled=0, busy_skipped=0)
    cursor = 0
    totals = dict(examined=0, disabled=0, busy_skipped=0)
    while True:
        async with factory.begin() as db:
            result = await disable_due_accounts(db, after_user_id=cursor)
        # 到这里数据库停用和版本已提交；缓存故障不能恢复旧登录。
        if result['disabled_ids']:
            await clean_user_sessions(get_redis(), result['disabled_ids'])
        totals['examined'] += result['examined']
        totals['disabled'] += len(result['disabled_ids'])
        totals['busy_skipped'] += result['busy_skipped']
        if result['examined'] < 100:
            return totals
        cursor = result['next_user_id']
