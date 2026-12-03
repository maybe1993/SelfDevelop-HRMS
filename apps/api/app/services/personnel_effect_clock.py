"""按上海业务日期办理已批准的转正、调动，到期判断由同一业务服务负责。"""
import asyncio
from contextlib import asynccontextmanager, suppress

from sqlalchemy import text

from app.core.db import get_sessionmaker, service_database_pool
from app.core.logging import get_logger

logger = get_logger('hrms.personnel_effects')


async def process_due_changes():
    from app.services.personnel_approval_effects import run_due

    factory = get_sessionmaker()
    from app.services.employment_account_expiry import process_due_accounts
    await process_due_accounts(factory=factory)
    async with factory() as db:
        # 更新服务早于数据库升级时，待新表就绪再开始。
        ready = await db.scalar(text("SELECT to_regclass('public.personnel_approval_effect') IS NOT NULL"))
        if not ready:
            return
    while True:
        async with factory.begin() as db:
            result = await run_due(db, limit=100)
        if result['examined'] < 100:
            return


async def _run():
    while True:
        try:
            await process_due_changes()
        except Exception as exc:
            # 不把员工档案、数据库参数或连接资料写进运行日志。
            logger.warning('本次到期人事变动暂未办完，将自动重试', extra={'error_type': type(exc).__name__})
        try:
            from app.services.contract_reminders import process_due_reminders
            await process_due_reminders(get_sessionmaker())
        except Exception as exc:
            logger.warning('本次合同到期提醒暂未发完，将自动重试', extra={'error_type': type(exc).__name__})
        try:
            from app.services.training_reminders import process_due_training_reminders
            await process_due_training_reminders(get_sessionmaker())
        except Exception as exc:
            logger.warning('本次培训开课提醒暂未发完，将自动重试', extra={'error_type': type(exc).__name__})
        try:
            from app.services.training_learning import review_due_training_certificates
            await review_due_training_certificates(get_sessionmaker())
        except Exception as exc:
            logger.warning('本次培训证书暂未发完，将自动重试', extra={'error_type': type(exc).__name__})
        try:
            from app.services.missing_punch_reminders import process_due_missing_punches
            await process_due_missing_punches(get_sessionmaker())
        except Exception as exc:
            logger.warning('本次缺卡提醒暂未发完，将自动重试', extra={'error_type': type(exc).__name__})
        try:
            from app.services.approval_due_reminders import process_due_flow_reminders
            await process_due_flow_reminders(get_sessionmaker())
        except Exception as exc:
            logger.warning('本次审批超时提醒暂未发完，将自动重试', extra={'error_type': type(exc).__name__})
        await asyncio.sleep(60)


@asynccontextmanager
async def personnel_lifespan(app):
    async with service_database_pool():
        worker = asyncio.create_task(_run(), name='due-personnel-changes')
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
