"""仅演练实际跨日检查中的业务操作，不能代替真实的零点检查。"""
from datetime import datetime, time, timedelta

import pytest

from app.services import attendance_period_review
from tests.live_period_midnight import SHANGHAI, exercise_period
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401


@pytest.mark.asyncio
async def test_deadline_rehearsal_checks_both_employees_and_independent_readback(
    contract_directory_reads, monkeypatch,
):
    tomorrow = datetime.now(SHANGHAI).date() + timedelta(days=1)

    async def advance_deadline(midnight):
        monkeypatch.setattr(attendance_period_review, 'shanghai_today', midnight.date)

    await exercise_period(contract_directory_reads, datetime.combine(tomorrow, time.min, SHANGHAI), advance_deadline)
