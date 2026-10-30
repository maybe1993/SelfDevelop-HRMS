"""请假事务错误转为通俗提示；异常时整次操作回滚。"""
from app.api.auth import ApiError
from app.services import leave_usage

async def apply_leave_usage(db,action,*args):
    try:return await getattr(leave_usage,action)(db,*args)
    except leave_usage.LeaveUsageError as exc:
        await db.rollback()
        raise ApiError('LEAVE_NOT_APPLIED',str(exc),status=409)
