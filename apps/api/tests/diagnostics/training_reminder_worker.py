"""由服务器培训检查启动一个独立进程，同时收到开始信号后投递提醒。"""
import asyncio
from datetime import date
import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.db import dispose_engine, get_sessionmaker
from app.services.training_reminders import check_training_reminders


async def run():
    assert make_url(get_settings().DATABASE_URL).database.startswith('isolated')
    try:
        async with get_sessionmaker().begin() as db:
            await db.execute(text('SELECT 1'))
            print('ready', flush=True)
            assert sys.stdin.readline().strip() == 'start'
            sent = await check_training_reminders(db, today=date.fromisoformat(sys.argv[1]))
        print(sent, flush=True)
    finally:
        await dispose_engine()


if __name__ == '__main__':
    asyncio.run(run())
