"""核对封存工资的个税反冲依据，供重开流程在同一事务内使用。"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail, PayrollTask, TaxLedger
from app.services.attendance_freshness import lock_employees
from app.services.payroll_tax import q2
from app.services.payroll_tax_settlement import BALANCES, amount


_LOCKED_DETAIL = ('locked', 'adjusted')
_MAX_LEDGER_AMOUNT = Decimal('99999999999999.9999')


@dataclass(frozen=True)
class TaxLedgerCheckpoint:
    id: int
    version: int
    months_paid: int
    basis: dict | None
    values: dict[str, Decimal]


@dataclass(frozen=True)
class PayrollReopenTaxCheck:
    status: Literal['direct', 'replay_required', 'manual_review']
    reason: str
    ledger_before: TaxLedgerCheckpoint | None = None
    current_ledger: TaxLedgerCheckpoint | None = None


@dataclass(frozen=True)
class _Settlement:
    input_id: int
    before: TaxLedgerCheckpoint | None
    after: dict[str, Decimal]

    @property
    def ledger_version(self) -> int:
        return self.before.version + 1 if self.before else 1

    def matches(self, ledger: TaxLedgerCheckpoint, period: str) -> bool:
        return (
            ledger.basis == {'version': 1, 'period': period, 'input_id': self.input_id}
            and ledger.months_paid == int(period[5:7])
            and ledger.version == self.ledger_version
            and (self.before is None or ledger.id == self.before.id)
            and ledger.values == self.after
        )


def _month(period: str) -> date:
    parsed = date.fromisoformat(period + '-01')
    if parsed.isoformat()[:7] != period:
        raise ValueError('工资月份无效')
    return parsed


def _integer(value: object, minimum: int, maximum: int | None = None) -> int:
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError('台账编号、月份或版本无效')
    return value


def _amount(value: object) -> Decimal:
    return amount(value, '税台账金额', maximum=_MAX_LEDGER_AMOUNT)


def _balances(values: dict) -> dict[str, Decimal]:
    balances = {key: _amount(values[key]) for key in BALANCES}
    if balances['cumulative_tax_free'] > balances['cumulative_income']:
        raise ValueError('累计免税收入无法核对')
    return balances


def _checkpoint(data: dict, month: int) -> TaxLedgerCheckpoint:
    basis = data['basis']
    if basis is not None and not isinstance(basis, dict):
        raise ValueError('台账依据无效')
    return TaxLedgerCheckpoint(
        _integer(data['id'], 1), _integer(data['version'], 1),
        _integer(data['months_paid'], 0, month), basis, _balances(data['values']),
    )


def _settlement(detail: PayrollDetail, task_period: str) -> _Settlement:
    month = _month(task_period).month
    snapshot = detail.tax_snapshot
    if (
        detail.period != task_period or not isinstance(snapshot, dict)
        or _integer(snapshot['employee_id'], 1) != detail.employee_id
        or snapshot['period'] != task_period
        or _amount(snapshot['month_tax']) != detail.tax
    ):
        raise ValueError('封存工资与个税依据不一致')
    _integer(snapshot['version'], 1, 1)
    before = snapshot['ledger_before']
    before = None if before is None else _checkpoint(before, month)
    opening = _balances(snapshot['opening'])
    opening_month = _integer(snapshot['opening']['months_paid'], 0, month)
    after = _balances(snapshot['after'])
    if before and (before.values != opening or before.months_paid != opening_month):
        raise ValueError('原台账与期初金额不一致')
    if after['cumulative_tax_paid'] != q2(opening['cumulative_tax_paid'] + detail.tax):
        raise ValueError('累计已扣税与本月税不一致')
    return _Settlement(_integer(snapshot['input_id'], 1), before, after)


async def check_payroll_reopen_tax(db: AsyncSession, detail_id: int) -> PayrollReopenTaxCheck:
    """持有员工事务锁核对。调用方如需考勤来源或工资任务锁，应先取得。"""
    employee_id = await db.scalar(select(PayrollDetail.employee_id).where(PayrollDetail.id == detail_id))
    if employee_id is None or not await lock_employees(db, [employee_id], no_key=True):
        return PayrollReopenTaxCheck('manual_review', '原工资明细不存在。')

    payroll_rows = select(PayrollDetail, PayrollTask.period, PayrollTask.status).join(
        PayrollTask, PayrollTask.id == PayrollDetail.task_id,
    ).where(PayrollDetail.employee_id == employee_id).execution_options(populate_existing=True)
    original = (await db.execute(payroll_rows.where(
        PayrollDetail.id == detail_id, PayrollTask.status == 'locked',
        PayrollDetail.status.in_(_LOCKED_DETAIL),
    ))).one_or_none()
    if original is None:
        return PayrollReopenTaxCheck('manual_review', '请核对原工资的锁定状态。')
    detail, period, _ = original

    try:
        tax_year = _month(period).year
        settlement = _settlement(detail, period)
        ledger = await db.scalar(select(TaxLedger).where(
            TaxLedger.employee_id == employee_id, TaxLedger.tax_year == tax_year,
        ).execution_options(populate_existing=True))
        if ledger is None:
            return PayrollReopenTaxCheck('manual_review', '请核对同一税年的当前个税台账。')
        current = _checkpoint(dict(
            id=ledger.id, version=ledger.version, months_paid=ledger.months_paid,
            basis=ledger.tax_basis, values={key: getattr(ledger, key) for key in BALANCES},
        ), 12)
        if not current.basis:
            raise ValueError('当前台账缺少个税依据')
        _integer(current.basis['version'], 1, 1)
        _integer(current.basis['input_id'], 1)
        current_period = current.basis['period']
        if _month(current_period).year != tax_year:
            raise ValueError('台账依据的税年不一致')
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return PayrollReopenTaxCheck('manual_review', '请核对封存个税明细与当前台账，部分资料缺失或不一致。')

    other_rows = (await db.execute(payroll_rows.where(
        PayrollDetail.id != detail_id,
        or_(PayrollDetail.status.in_(_LOCKED_DETAIL), PayrollTask.status == 'locked'),
        or_(
            PayrollDetail.period.between(period, f'{tax_year:04d}-12'),
            PayrollTask.period.between(period, f'{tax_year:04d}-12'),
        ),
    ))).all()
    if settlement.matches(current, period) and not other_rows:
        return PayrollReopenTaxCheck('direct', '原个税封存资料与本税年台账一致。', settlement.before, current)

    if (
        current_period > period and current.version > settlement.ledger_version
        and (settlement.before is None or current.id == settlement.before.id)
    ):
        matching_successors = 0
        for successor, successor_period, task_status in other_rows:
            if (
                successor_period != current_period or task_status != 'locked'
                or successor.status not in _LOCKED_DETAIL
            ):
                continue
            try:
                if _settlement(successor, successor_period).matches(current, successor_period):
                    matching_successors += 1
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
        if matching_successors == 1:
            return PayrollReopenTaxCheck(
                'replay_required', '本税年已有后续锁定工资，须保留当前台账并核对后续月份。',
                settlement.before, current,
            )

    return PayrollReopenTaxCheck(
        'manual_review', '请核对同月其他批次、后续锁定工资或台账的变动记录。',
        settlement.before, current,
    )
