"""保存及读取与当前年度台账同一版本的逐月个税依据。调用方负责员工、台账锁及提交。"""

from copy import deepcopy
from decimal import Decimal
from hmac import compare_digest
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import TaxLedger
from app.models.payroll_tax_generation import PayrollTaxGeneration
from app.services.annual_payment_ledger import signed
from app.services.payroll_tax_settlement import BALANCES, TaxSettlementError


SCHEMA = 'payroll-tax-generation-v1'


def _invalid():
    return TaxSettlementError('年度个税台账与逐月过账依据无法核对，请检查原记录。')


def _positive_id(value):
    return type(value) is int and value > 0


def _balances(value):
    if not isinstance(value, dict) or set(value) != set(BALANCES):
        raise _invalid()
    result = {}
    for field in BALANCES:
        number = value[field]
        if not isinstance(number, str) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', number):
            raise _invalid()
        result[field] = Decimal(number)
    return result


def _validate(ledger, snapshot, cause_detail_id):
    keys = ('employee_id', 'tax_year', 'ledger_id', 'ledger_version')
    expected = (ledger.employee_id, ledger.tax_year, ledger.id, ledger.version)
    if (not isinstance(snapshot, dict) or snapshot.get('schema') != SCHEMA
            or not all(_positive_id(snapshot.get(k)) for k in keys)
            or tuple(snapshot[k] for k in keys) != expected
            or not isinstance(snapshot.get('entries'), list) or not snapshot['entries']):
        raise _invalid()
    anchors = set()
    effective = set()
    previous_period = ''
    previous_after = None
    for entry in snapshot['entries']:
        if not isinstance(entry, dict):
            raise _invalid()
        period = entry.get('period')
        anchor = entry.get('anchor_detail_id')
        detail = entry.get('effective_detail_id')
        if (not isinstance(period, str) or not re.fullmatch(r'[0-9]{4}-(?:0[1-9]|1[0-2])', period)
                or int(period[:4]) != ledger.tax_year or period < previous_period
                or not _positive_id(anchor) or anchor in anchors
                or not _positive_id(detail) or detail in effective):
            raise _invalid()
        anchors.add(anchor)
        effective.add(detail)
        opening = _balances(entry.get('opening'))
        if previous_after is not None and opening != previous_after:
            raise _invalid()
        previous_period, previous_after = period, _balances(entry.get('after'))

    if (cause_detail_id not in anchors and cause_detail_id not in effective
            or not isinstance(ledger.tax_basis, dict) or ledger.tax_basis.get('period') != previous_period
            or ledger.months_paid != int(previous_period[5:])
            or previous_after != {field: getattr(ledger, field) for field in BALANCES}):
        raise _invalid()


def _signature(snapshot, revision_id, detail_id):
    return signed(dict(snapshot=snapshot, cause_revision_id=revision_id, cause_detail_id=detail_id))


def _verified(row):
    expected = _signature(row.snapshot, row.cause_revision_id, row.cause_detail_id)
    if not isinstance(row.calculation_ref, str) or not compare_digest(row.calculation_ref, expected):
        raise _invalid()


def _marked(ledger):
    basis = ledger.tax_basis
    if not isinstance(basis, dict) or 'history_version' not in basis:
        return False
    marker = basis['history_version']
    if not _positive_id(marker) or marker != ledger.version:
        raise _invalid()
    return True


async def _latest(db, ledger):
    return await db.scalar(select(PayrollTaxGeneration).where(
        PayrollTaxGeneration.ledger_id == ledger.id,
    ).order_by(PayrollTaxGeneration.ledger_version.desc()).limit(1).execution_options(populate_existing=True))


async def current_tax_generation(db: AsyncSession, ledger: TaxLedger) -> PayrollTaxGeneration | None:
    row = await _latest(db, ledger)
    if not _marked(ledger):
        if row is not None:
            raise _invalid()
        return None
    if row is None or row.ledger_version != ledger.version:
        raise _invalid()
    _verified(row)
    _validate(ledger, row.snapshot, row.cause_detail_id)
    return row


async def save_tax_generation(db: AsyncSession, ledger: TaxLedger, *, snapshot: dict,
                              cause_revision_id: int | None, cause_detail_id: int) -> PayrollTaxGeneration:
    if (not _marked(ledger) or not _positive_id(cause_detail_id)
            or (cause_revision_id is not None and not _positive_id(cause_revision_id))):
        raise _invalid()
    _validate(ledger, snapshot, cause_detail_id)
    signature = _signature(snapshot, cause_revision_id, cause_detail_id)
    latest = await _latest(db, ledger)
    if latest is not None:
        _verified(latest)
        if latest.ledger_version == ledger.version:
            if latest.calculation_ref != signature:
                raise _invalid()
            return latest
        if latest.ledger_version + 1 != ledger.version:
            raise _invalid()
    row = PayrollTaxGeneration(ledger_id=ledger.id, ledger_version=ledger.version,
        cause_revision_id=cause_revision_id, cause_detail_id=cause_detail_id,
        snapshot=deepcopy(snapshot), calculation_ref=signature)
    db.add(row)
    await db.flush()
    return row
