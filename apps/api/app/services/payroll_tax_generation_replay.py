"""接续已生效的逐月个税记录，保留原工资和该税年之前的各次累计。"""

from sqlalchemy import update

from app.models.payroll import PayrollDetail, TaxLedger
from app.services import payroll_reopen_tax as sealed
from app.services.payroll_tax_generation_store import SCHEMA, save_tax_generation
from app.services.payroll_tax_settlement import BALANCES, TaxSettlementError, digest, money_text


def _opening(entries, count):
    if count:
        previous = entries[count - 1]
        return {**previous['after'], 'months_paid': int(previous['period'][5:])}
    first = entries[0]
    months_paid = first.get('opening_months_paid')
    if type(months_paid) is not int or not 0 <= months_paid <= 12:
        raise TaxSettlementError('本税年保存的首份个税期初月份无法核对。')
    return {**first['opening'], 'months_paid': months_paid}


def generation_opening(generation, period):
    entries = generation.snapshot['entries']
    count = next((i for i, entry in enumerate(entries) if entry['period'] > period), len(entries))
    return _opening(entries, count)


async def _tax_entry(db, detail, anchor_id, opening):
    period = sealed._month(detail.period)
    # 锁定后的工资仍按它当时留存的政策、申报资料和税前工资来源核对。
    inputs, policy = await sealed._sealed_tax_settings(db, detail, period)
    result = sealed._rebuild_tax(detail, period.year, sealed._balances(opening), inputs, policy)
    return dict(
        anchor_detail_id=anchor_id, effective_detail_id=detail.id, period=detail.period,
        opening={key: money_text(opening[key]) for key in BALANCES},
        opening_months_paid=opening['months_paid'],
        after={key: money_text(getattr(result.ledger_after, key)) for key in BALANCES},
        tax=money_text(result.month_tax), source_ref=digest(detail.tax_snapshot),
        input_id=detail.tax_snapshot['input_id'],
    )


async def replay_tax_at_position(db, entries, detail, *, replaced_detail_id=None):
    """在同一税年追加一笔工资或替换指定版本，返回接续后的逐笔累计。"""
    _month = detail.period
    try:
        if replaced_detail_id is None:
            index = next((i for i, row in enumerate(entries) if row['period'] > _month), len(entries))
            anchor_id, remaining = detail.id, entries[index:]
        else:
            index = next(i for i, row in enumerate(entries)
                         if row['effective_detail_id'] == replaced_detail_id and row['period'] == _month)
            anchor_id, remaining = entries[index]['anchor_detail_id'], entries[index + 1:]
        opening = _opening(entries, index)
        if opening['months_paid'] > int(_month[5:]):
            raise ValueError('本月早于已经核对的个税期初')
        new_entry = await _tax_entry(db, detail, anchor_id, opening)
        if sealed._amount(new_entry['tax']) != detail.tax:
            raise ValueError('本次试算与前面月份核对出的税额不一致')
        if (sealed._balances(new_entry['after']) != sealed._balances(detail.tax_snapshot['after'])
                or sealed._balances(new_entry['opening']) != sealed._balances(detail.tax_snapshot['opening'])):
            raise ValueError('本次试算和现行个税累计的期初或结果已经变化')
        amended = [*entries[:index], new_entry]
        for entry in remaining:
            successor = await db.get(PayrollDetail, entry['effective_detail_id'], populate_existing=True)
            if (successor is None or successor.status not in sealed._LOCKED_DETAIL
                    or successor.employee_id != detail.employee_id or successor.period != entry['period']
                    or digest(successor.tax_snapshot) != entry['source_ref']):
                raise ValueError('后续已锁工资的个税依据无法核对')
            amended.append(await _tax_entry(db, successor, entry['anchor_detail_id'], _opening(amended, len(amended))))
        return amended
    except (AttributeError, StopIteration, *sealed._INVALID_EVIDENCE):
        raise TaxSettlementError('当前或后续工资的个税依据需要重新核对，本次没有更新累计。') from None


async def apply_tax_generation(db, ledger, entries, *, cause_detail_id, cause_revision_id=None):
    """调用方持有员工锁并核对原代。随工资事务一起更新当前累计并保存本次依据。"""
    last = entries[-1]
    version = ledger.version + 1
    new_ledger = await db.scalar(update(TaxLedger).where(
        TaxLedger.id == ledger.id, TaxLedger.version == ledger.version,
    ).values(
        **sealed._balances(last['after']), version=version, months_paid=int(last['period'][5:]),
        tax_basis=dict(version=1, period=last['period'], input_id=last['input_id'], history_version=version),
    ).returning(TaxLedger).execution_options(populate_existing=True))
    if new_ledger is None:
        raise TaxSettlementError('个税累计已经变化，请重新核对试算金额。')
    snapshot = dict(schema=SCHEMA, employee_id=new_ledger.employee_id, tax_year=new_ledger.tax_year,
                    ledger_id=new_ledger.id, ledger_version=version, entries=entries)
    return await save_tax_generation(
        db, new_ledger, snapshot=snapshot, cause_detail_id=cause_detail_id, cause_revision_id=cause_revision_id,
    )


async def verified_entries(db, ledger, generation):
    """逐一核对仍在采用的工资、封存依据和重算后的累计，拒绝遗漏或重复。"""
    from sqlalchemy import select, or_
    from app.models.payroll import PayrollTask
    from app.services.payroll_current_detail import current_payroll_detail

    entries = generation.snapshot['entries']
    start, end = f'{ledger.tax_year}-01', f'{ledger.tax_year}-12'
    rows = (await db.execute(select(PayrollDetail, PayrollTask.period, PayrollTask.status)
        .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id).where(
            PayrollDetail.employee_id == ledger.employee_id, current_payroll_detail(),
            or_(PayrollTask.status == 'locked', PayrollDetail.status.in_(sealed._LOCKED_DETAIL)),
            or_(PayrollDetail.period.between(start, end), PayrollTask.period.between(start, end)),
        ).execution_options(populate_existing=True))).all()
    active = {detail.id: detail for detail, period, status in rows
              if detail.period == period and status == 'locked' and detail.status in sealed._LOCKED_DETAIL}
    try:
        if (len(active) != len(rows) or len(rows) != len(entries)
                or ledger.tax_basis != dict(version=1, history_version=ledger.version,
                    period=entries[-1]['period'], input_id=entries[-1]['input_id'])):
            raise ValueError()
        for index, entry in enumerate(entries):
            detail = active[entry['effective_detail_id']]
            if (sealed._amount(detail.tax_snapshot['month_tax']) != detail.tax
                    or detail.tax_snapshot['employee_id'] != detail.employee_id
                    or detail.tax_snapshot['period'] != detail.period
                    or await _tax_entry(db, detail, entry['anchor_detail_id'], _opening(entries, index)) != entry):
                raise ValueError()
    except (AttributeError, *sealed._INVALID_EVIDENCE):
        raise TaxSettlementError('本年工资和个税记录无法逐笔对应，请先核对已锁工资。') from None
    return entries
