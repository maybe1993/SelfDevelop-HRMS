"""服务器隔离测试夹具。提供真实首次锁定及三种当前病假来源。"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace

import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.models.approval import ApprovalBusinessEffect, FlowInstance
from app.models.attendance import AttendanceChange, LeaveRecord
from app.models.payroll import PayrollCurrentDetail, PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.payroll_tax_generation import PayrollTaxGeneration
from app.models.sick_leave_payroll_review import SickLeavePayrollReview
from app.services.attendance_freshness import leave_changed, lock_employees, lock_sources
from app.services.request_contract import minute, normalize_detail, payload_hash
from app.services.sick_leave_pay_attendance import load_sick_leave_pay_attendance
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import TRIAL_GRANTS, register, remove_synthetic_history
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401
from tests.test_sick_leave_pay_attendance import DAY, _approval
from tests.test_sick_leave_payroll_flow import (  # noqa: F401
    VISIBLE, read_statement, review_payload, save_review, sick_payroll, trial,
)


FIRST, LAST = date(2026, 11, 1), date(2026, 11, 30)
REOPEN_GRANTS = [*TRIAL_GRANTS, 'payroll:sick_leave_assess', 'payroll:lock']


@dataclass(frozen=True)
class SickSource:
    leave_id: int
    approval_id: int
    payload_hash: str
    day: date
    sick_minutes: int


@dataclass
class SickReopenCase:
    sample: SimpleNamespace
    original: PayrollDetail
    specialist: AsyncClient
    initial_review: dict
    original_statement: dict
    original_source: SickSource
    baseline: dict = field(init=False)
    added_sources: list[SickSource] = field(default_factory=list, init=False)

    @property
    def base(self):
        return f'/api/v1/payroll/tasks/{self.original.task_id}/reopen'

    def trial_url(self, revision_id):
        return f'{self.base}/revisions/{revision_id}/trial'

    async def register_reopen(self, key='sick-reopen-registered'):
        return await register(self.specialist, self.base, self.sample.eid, key)

    async def read_sources(self):
        """读取最新批准分钟，供测试独立对照重开试算返回值。"""
        async with self.sample.factory() as db:
            return await load_sick_leave_pay_attendance(db, employee_id=self.sample.eid, start=FIRST, end=LAST)

    async def stored_state(self):
        """原件及当前指向分开读回，保留全部业务字段、原核定和个税历史。"""
        employee_id, original_id = self.sample.eid, self.original.id
        leave_ids = [source.leave_id for source in [self.original_source, *self.added_sources]]
        approval_ids = [source.approval_id for source in [self.original_source, *self.added_sources]]
        async with self.sample.factory() as db:
            queries = {
                'original_detail': select(PayrollDetail.__table__).where(PayrollDetail.id == original_id),
                'original_task': select(PayrollTask.__table__).where(PayrollTask.id == self.original.task_id),
                'original_items': select(PayrollDetailItem.__table__).where(
                    PayrollDetailItem.detail_id == original_id,
                ).order_by(PayrollDetailItem.id),
                'original_reviews': select(SickLeavePayrollReview.__table__).where(
                    SickLeavePayrollReview.detail_id == original_id,
                ).order_by(SickLeavePayrollReview.version),
                'current': select(PayrollCurrentDetail.detail_id).where(
                    PayrollCurrentDetail.employee_id == employee_id,
                    PayrollCurrentDetail.task_id == self.original.task_id,
                ),
                'ledger': select(TaxLedger.__table__).where(TaxLedger.employee_id == employee_id)
                    .order_by(TaxLedger.id),
                'tax_history': select(PayrollTaxGeneration.__table__).join(
                    TaxLedger, PayrollTaxGeneration.ledger_id == TaxLedger.id,
                ).where(TaxLedger.employee_id == employee_id).order_by(PayrollTaxGeneration.ledger_version),
                'approvals': select(FlowInstance.__table__).where(FlowInstance.id.in_(approval_ids))
                    .order_by(FlowInstance.id),
                'effects': select(ApprovalBusinessEffect.__table__).where(
                    ApprovalBusinessEffect.instance_id.in_(approval_ids),
                ).order_by(ApprovalBusinessEffect.instance_id),
                'leaves': select(LeaveRecord.__table__).where(LeaveRecord.id.in_(leave_ids)).order_by(LeaveRecord.id),
            }
            return {key: (await db.execute(query)).all() for key, query in queries.items()}

    async def add_sick_leave(self, *, day=DAY + timedelta(days=1), start='09:00', end='14:00'):
        """次日默认新增半天。只造本例已批准来源三表并通过考勤入口重算。"""
        source = await self._insert_approved_source(day, start, end)
        await self._recalculate_attendance()
        return source

    async def correct_sick_leave(self, *, start='09:00', end='11:00'):
        """同日默认改成两小时。保留旧申请和生效凭据，取消旧请假后登记已批准的新来源。"""
        await self._cancel_original()
        return await self.add_sick_leave(day=self.original_source.day, start=start, end=end)

    async def cancel_sick_leave(self):
        """从考勤请假正常取消原病假，保留原审批和工资核定。"""
        await self._cancel_original()
        await self._recalculate_attendance()

    async def _cancel_original(self):
        response = await self.sample.a.patch(
            f'/api/v1/attendance/leaves/{self.original_source.leave_id}', json={'status': 'cancelled'},
        )
        assert response.status_code == 200, response.text
        assert (response.json()['id'], response.json()['status']) == (self.original_source.leave_id, 'cancelled')

    async def _recalculate_attendance(self):
        response = await self.sample.a.post('/api/v1/attendance/calculate', json={
            'start_date': str(FIRST), 'end_date': str(LAST), 'employee_ids': [self.sample.eid], 'use_schedule': True,
        })
        assert response.status_code == 200, response.text

    async def _insert_approved_source(self, day, start, end):
        assert FIRST <= day <= LAST
        first, last = minute(start), minute(end, True)
        # 上层工资事务夹具使用八小时班，其中 12:00 到 13:00 休息。
        minutes = sum(max(0, min(last, right) - max(first, left)) for left, right in ((540, 720), (780, 1080)))
        assert 0 < minutes <= 480 and first < last
        days = (Decimal(minutes) / 480).quantize(Decimal('.000001'), rounding=ROUND_HALF_UP)
        row, effect, inst = _approval(1, start, end, first=day, last=day, employee_id=self.sample.eid)
        row.pop('id')
        inst.pop('id')
        detail = normalize_detail('leave', {
            'start_date': str(day), 'end_date': str(day), 'start_time': start, 'end_time': end,
            'leave_type': 'sick', 'days': str(days),
        })
        form = inst['form_snapshot']
        checksum = payload_hash('leave', form['title'], detail, self.sample.eid)
        inst['form_snapshot'] = {**form, **detail, '_request': {**form['_request'], 'payload_hash': checksum}}
        row['leave_days'] = Decimal(detail['days'])
        async with self.sample.factory.begin() as db:
            await lock_sources(db)
            await lock_employees(db, [self.sample.eid], no_key=True)
            old_flow = await db.get(FlowInstance, self.original_source.approval_id)
            approved = FlowInstance(**inst, template_version_id=old_flow.template_version_id,
                                    applicant_id=old_flow.applicant_id)
            db.add(approved)
            await db.flush()
            leave = LeaveRecord(**(row | {'approval_instance_id': approved.id}))
            db.add(leave)
            await db.flush()
            db.add(ApprovalBusinessEffect(**(effect | {
                'instance_id': approved.id, 'leave_record_id': leave.id, 'payload_hash': checksum,
            })))
            await leave_changed(db, leave)
            source = SickSource(leave.id, approved.id, checksum, day, minutes)
        self.added_sources.append(source)
        return source


@pytest_asyncio.fixture
async def sick_reopen_case(sick_payroll):
    sample = sick_payroll
    task_id = sample.tids[0]
    case = None
    try:
        specialist = await role_login(sample, REOPEN_GRANTS, VISIBLE)
        detail_id = await trial(sample, specialist)
        pending = await read_statement(specialist, detail_id)
        assert pending['sick_leave']['status'] == 'pending'
        initial = await save_review(specialist, detail_id, review_payload(pending, '10.00'))
        assert await trial(sample, specialist) == detail_id
        original = await _lock(sample, task_id)
        statement = await read_statement(specialist, original.id)
        assert statement['status'] == 'locked' and statement['sick_leave']['status'] == 'applied'
        assert statement['sick_leave']['review']['id'] == initial['id']
        assert Decimal(statement['sick_leave']['result']['target_pay']) == 25
        assert Decimal(statement['sick_leave']['result']['adjustment']) == 15
        assert original.id == detail_id and original.gross_pay == Decimal('100015')
        case = SickReopenCase(sample, original, specialist, initial, statement,
            SickSource(sample.sick_leave_id, sample.sick_approval_id, sample.sick_approval_hash, DAY, 240))
        case.baseline = await case.stored_state()
        [adopted] = case.baseline['original_reviews']
        [ledger] = case.baseline['ledger']
        [effect] = case.baseline['effects']
        assert adopted.id == initial['id']
        assert (ledger.version, ledger.cumulative_income, ledger.cumulative_tax_paid) == (
            1, original.gross_pay, original.tax,
        )
        assert Decimal(original.tax_snapshot['month_tax']) == original.tax
        assert (effect.leave_record_id, effect.instance_id, effect.payload_hash) == (
            sample.sick_leave_id, sample.sick_approval_id, sample.sick_approval_hash,
        )
        assert case.baseline['current'] == [(original.id,)]
        yield case
    finally:
        added = case.added_sources if case is not None else []
        leave_ids = [sample.sick_leave_id, *(source.leave_id for source in added)]
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid)
            # 先移除本例个税版本对修订的引用，再清修订草稿。首次病假核定随工资明细级联清理。
            await remove_synthetic_history(db, sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))
            # 原病假由外层夹具清理，本层先移除原病假取消和新增病假所产生的考勤事件。
            await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id == sample.eid,
                                                           AttendanceChange.leave_record_id.in_(leave_ids)))
            if added:
                approval_ids = [source.approval_id for source in added]
                new_leave_ids = [source.leave_id for source in added]
                await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id.in_(approval_ids)))
                await db.execute(delete(LeaveRecord).where(LeaveRecord.employee_id == sample.eid,
                                                          LeaveRecord.id.in_(new_leave_ids)))
                await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(approval_ids)))
