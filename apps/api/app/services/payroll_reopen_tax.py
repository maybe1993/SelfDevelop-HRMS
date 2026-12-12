"""核对封存工资的个税反冲依据，供重开流程在同一事务内使用。"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail, PayrollTask, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.services.absence_payroll import prepare as prepare_absence
from app.services.annual_payment_ledger import check_basis as check_annual_basis
from app.services.attendance_freshness import lock_employees
from app.services.payroll_calc import PayrollRuleError, SalaryItem
from app.services.payroll_current_detail import current_payroll_detail
from app.services.payroll_tax import TaxBracket, TaxInput, TaxLedgerState, TaxResult, TaxRuleError, compute_tax
from app.services.payroll_tax_settlement import BALANCES, amount, digest, input_parameters, money_text, policy_parameters


_LOCKED_DETAIL = ('locked', 'adjusted')
_MAX_LEDGER_AMOUNT = Decimal('99999999999999.9999')
_INVALID_EVIDENCE = (KeyError, TypeError, ValueError, ArithmeticError, PayrollRuleError, TaxRuleError)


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
    generation_entries: tuple[dict, ...] | None = None


@dataclass(frozen=True)
class _Settlement:
    input_id: int
    before: TaxLedgerCheckpoint | None
    after: dict[str, Decimal]

    @property
    def ledger_version(self) -> int:
        return self.before.version + 1 if self.before else 1

    def matches(self, ledger: TaxLedgerCheckpoint, period: str) -> bool:
        basis = ledger.basis
        return (
            basis is not None and type(basis.get('version')) is int and type(basis.get('input_id')) is int
            and basis == {'version': 1, 'period': period, 'input_id': self.input_id}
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


async def _sealed_tax_settings(db: AsyncSession, detail: PayrollDetail, period: date) -> tuple[dict, dict]:
    snapshot = detail.tax_snapshot
    row = (await db.execute(select(PayrollTaxInput, PayrollTaxPolicy).join(
        PayrollTaxPolicy, PayrollTaxPolicy.id == PayrollTaxInput.policy_id,
    ).where(
        PayrollTaxInput.id == _integer(snapshot['input_id'], 1),
        PayrollTaxInput.version == _integer(snapshot['input_version'], 1),
        PayrollTaxInput.employee_id == detail.employee_id,
        PayrollTaxInput.period == detail.period,
        PayrollTaxPolicy.id == _integer(snapshot['policy_id'], 1),
        PayrollTaxPolicy.effective_from <= period,
    ).execution_options(populate_existing=True))).one_or_none()
    if row is None:
        raise ValueError('封存个税资料的原版本无法核对')
    tax_input, policy = row
    parameters = policy_parameters(policy.parameters)
    if (
        digest(tax_input.parameters) != snapshot['input_digest']
        or digest(parameters) != snapshot['policy_digest']
        or policy.source != snapshot['policy_source']
    ):
        raise ValueError('封存个税资料的原版本内容不一致')
    return input_parameters(tax_input.parameters), parameters


def _sealed_tax_income(detail: PayrollDetail) -> Decimal:
    snapshot = detail.tax_snapshot
    income = _amount(detail.gross_pay)
    annual = detail.annual_payroll_basis
    absence = detail.absence_payroll_basis
    marker = None
    reduction = Decimal(0)
    if annual is not None:
        check_annual_basis(annual)
        sources = annual['sources']
        result = sources['result']
        if (
            annual['employee_id'] != detail.employee_id or annual['period'] != detail.period
            or sources['kind'] != 'annual-payroll-live-v1' or sources['absence'] != absence
            or any(_amount(result[key]) != getattr(detail, key) for key in (
                'gross_pay', 'taxable_income', 'si_employee', 'hf_employee', 'tax',
            ))
        ):
            raise ValueError('封存年度工资金额或归属不一致')
        reduction = _amount(sources['tax_adjustment']['result']['tax_income_reduction'])
        marker = 'annual_wage_adjustment'
    else:
        attendance = detail.attendance_snapshot
        if not isinstance(attendance, dict):
            raise ValueError('封存考勤依据缺失')
        closed = attendance.get('closing_attendance')
        if closed is not None and not isinstance(closed, dict):
            raise ValueError('封存旷工考勤依据无效')
        minutes = closed.get('absent_minutes', 0) if closed is not None else 0
        if absence is not None:
            if (not isinstance(absence, dict) or not isinstance(absence.get('fields'), dict)
                    or not isinstance(absence.get('restored_fields'), dict)):
                raise ValueError('封存旷工工资项目缺失或格式不一致')
            rebuilt = prepare_absence(
                [SalaryItem(**item) for item in absence['items']],
                {key: Decimal(value) for key, value in absence['fields'].items()},
                {key: Decimal(value) for key, value in absence['restored_fields'].items()},
                attendance,
            )
            if (
                rebuilt is None or rebuilt != absence
                or _amount(rebuilt['result']['gross_pay']) != income
                or _amount(rebuilt['result']['taxable_income']) != detail.taxable_income
            ):
                raise ValueError('封存旷工计税依据无法核对')
            reduction = _amount(rebuilt['result']['tax_income_reduction'])
            marker = 'absence_wage_adjustment'
        elif minutes:
            raise ValueError('封存旷工计税依据缺失')

    markers = {'annual_wage_adjustment', 'absence_wage_adjustment'} & snapshot.keys()
    if markers != ({marker} if marker else set()) or reduction > income:
        raise ValueError('封存计税扣减归属或金额不一致')
    if marker:
        adjustment = snapshot[marker]
        if (
            _amount(adjustment['amount']) != reduction
            or _amount(adjustment['payroll_gross']) != income
            or _amount(adjustment['tax_income']) != income - reduction
            or (marker == 'absence_wage_adjustment' and adjustment['absent_minutes'] != absence['absent_minutes'])
        ):
            raise ValueError('封存计税扣减金额不一致')
    return income - reduction


def _rebuild_tax(detail: PayrollDetail, year: int, opening: dict, inputs: dict, policy: dict) -> TaxResult:
    income = _sealed_tax_income(detail)
    tax_free = income - _amount(detail.taxable_income)
    if tax_free < 0:
        raise ValueError('封存免税收入无法核对')
    employment_months = _integer(detail.tax_snapshot['employment']['months'], 0, int(detail.period[5:7]))
    return compute_tax(
        TaxInput(
            income=income, tax_free_income=tax_free,
            special_deduction=_amount(detail.si_employee) + _amount(detail.hf_employee),
            special_additional={key: Decimal(value) for key, value in inputs['special_additional'].items()},
            other_deduction=Decimal(inputs['other_deduction']), month_index=employment_months,
        ),
        TaxLedgerState(tax_year=year, **opening),
        monthly_threshold=Decimal(policy['monthly_threshold']),
        brackets=tuple(TaxBracket(
            Decimal(row['lower']), Decimal(row['upper']) if row['upper'] is not None else None,
            Decimal(row['rate']), Decimal(row['quick_deduction']),
        ) for row in policy['brackets']),
        allow_zero_employment_months=employment_months == 0,
    )


async def _settlement(db: AsyncSession, detail: PayrollDetail, task_period: str) -> _Settlement:
    period = _month(task_period)
    month = period.month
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
    inputs, policy = await _sealed_tax_settings(db, detail, period)
    if not (before and before.basis and before.basis.get('version') == 1):
        approved_opening = inputs['opening']
        if (
            approved_opening is None or _balances(approved_opening) != opening
            or approved_opening['months_paid'] != opening_month
        ):
            raise ValueError('封存期初与原个税核对资料不一致')
    rebuilt = _rebuild_tax(detail, period.year, opening, inputs, policy)
    if rebuilt.month_tax != detail.tax or any(getattr(rebuilt.ledger_after, key) != after[key] for key in BALANCES):
        raise ValueError('封存工资与累计个税的增量不一致')
    if snapshot['explanation'] != {key: money_text(value) for key, value in rebuilt.to_dict().items()}:
        raise ValueError('封存工资条的个税说明与原工资推算结果不一致')
    return _Settlement(snapshot['input_id'], before, after)


async def _sealed_successors_match(db, rows, original, original_period, current):
    """Follow each recorded successor and verify that no settlement was omitted or changed."""
    successors = []
    for detail, period, task_status in rows:
        if period <= original_period or task_status != 'locked' or detail.status not in _LOCKED_DETAIL:
            return False
        entry = await _settlement(db, detail, period)
        successors.append((period, entry))
    if not successors:
        return False

    period, previous = original_period, original
    for following_period, following in sorted(successors, key=lambda entry: (entry[0], entry[1].ledger_version)):
        before = following.before
        if before is None or before.id != current.id or not previous.matches(before, period):
            return False
        period, previous = following_period, following
    return previous.matches(current, period)


async def legacy_tax_year_entries(db, employee_id: int, tax_year: int, current: TaxLedgerCheckpoint) -> list[dict]:
    """以目前的有效工资回溯已封存的个税入账，供需要改正累计的操作核对。"""
    year_start, year_end = f'{tax_year:04d}-01', f'{tax_year:04d}-12'
    payrolls = (await db.execute(select(PayrollDetail, PayrollTask.period, PayrollTask.status).join(
        PayrollTask, PayrollTask.id == PayrollDetail.task_id,
    ).where(
        PayrollDetail.employee_id == employee_id, current_payroll_detail(),
        or_(PayrollDetail.status.in_(_LOCKED_DETAIL), PayrollTask.status == 'locked'),
        or_(PayrollDetail.period.between(year_start, year_end), PayrollTask.period.between(year_start, year_end)),
    ).execution_options(populate_existing=True))).all()
    settlements = []
    for detail, period, task_status in payrolls:
        if detail.status not in _LOCKED_DETAIL or task_status != 'locked':
            raise ValueError('本税年有未正确锁定的工资明细，请先核对。')
        settlements.append((detail, await _settlement(db, detail, period)))
    ordered = sorted(settlements, key=lambda entry: (entry[0].period, entry[1].ledger_version))

    entries = []
    previous = None
    for detail, settlement in ordered:
        source = detail.tax_snapshot
        if previous is not None and (settlement.before is None
                or settlement.before.id != current.id
                or not previous.matches(settlement.before, entries[-1]['period'])):
            raise ValueError('已锁工资的累计个税未能逐笔接续，请先核对。')
        entries.append(dict(
            anchor_detail_id=detail.id, effective_detail_id=detail.id, period=detail.period,
            opening={key: money_text(source['opening'][key]) for key in BALANCES},
            opening_months_paid=source['opening']['months_paid'],
            after={key: money_text(value) for key, value in settlement.after.items()},
            tax=money_text(detail.tax), source_ref=digest(source), input_id=settlement.input_id,
        ))
        previous = settlement

    if previous is None or not previous.matches(current, entries[-1]['period']):
        raise ValueError('已锁工资与本税年当前累计不一致，请先核对。')
    return entries


async def check_payroll_reopen_tax(db: AsyncSession, detail_id: int) -> PayrollReopenTaxCheck:
    """持有员工事务锁核对。调用方如需考勤来源或工资任务锁，应先取得。"""
    employee_id = await db.scalar(select(PayrollDetail.employee_id).where(PayrollDetail.id == detail_id))
    if employee_id is None or not await lock_employees(db, [employee_id], no_key=True):
        return PayrollReopenTaxCheck('manual_review', '原工资明细不存在。')

    payroll_rows = select(PayrollDetail, PayrollTask.period, PayrollTask.status).join(
        PayrollTask, PayrollTask.id == PayrollDetail.task_id,
    ).where(PayrollDetail.employee_id == employee_id, current_payroll_detail()).execution_options(populate_existing=True)
    original = (await db.execute(payroll_rows.where(
        PayrollDetail.id == detail_id, PayrollTask.status == 'locked',
        PayrollDetail.status.in_(_LOCKED_DETAIL),
    ))).one_or_none()
    if original is None:
        return PayrollReopenTaxCheck('manual_review', '请核对原工资的锁定状态。')
    detail, period, _ = original

    try:
        tax_year = _month(period).year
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
        from app.services.payroll_tax_generation_store import current_tax_generation
        generation = await current_tax_generation(db, ledger)
        if generation is not None:
            from app.services.payroll_tax_generation_replay import verified_entries
            entries = await verified_entries(db, ledger, generation)
            index = [e['effective_detail_id'] for e in entries].index(detail.id)
            later = index + 1 < len(entries)
            return PayrollReopenTaxCheck('replay_required' if later else 'direct',
                '已核对本年个税记录，后续月份将按顺序重新核对。' if later else '本期工资与当前累计个税一致。',
                current_ledger=current, generation_entries=tuple(entries))
        settlement = await _settlement(db, detail, period)
    except _INVALID_EVIDENCE:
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
        try:
            successors_match = await _sealed_successors_match(db, other_rows, settlement, period, current)
        except _INVALID_EVIDENCE:
            successors_match = False
        if successors_match:
            return PayrollReopenTaxCheck(
                'replay_required', '本税年已有后续锁定工资，须保留当前台账并核对后续月份。',
                settlement.before, current,
            )

    return PayrollReopenTaxCheck(
        'manual_review', '请核对同月其他批次、后续锁定工资或台账的变动记录。',
        settlement.before, current,
    )
