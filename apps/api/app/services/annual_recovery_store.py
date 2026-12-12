"""年度收回真实记录的完整核对；调用方持有员工事务锁并核对当前登录。"""
import hashlib
from decimal import Decimal
from sqlalchemy import select
from app.models.annual_payment import AnnualBalanceEvent
from app.models.annual_recovery import AnnualRecoveryRegistration, AnnualRecoveryEvent
from app.models.payroll import PayrollDetail
from app.services.annual_payment_ledger import signed, history
from app.services.annual_payment_projection import AnnualPaymentError, year_entitlement
from app.services.annual_recovery_recheck import replay, normalize_event, effective_registration
from app.services.annual_recovery_sources import candidates


def registration_values(row):
    return dict(employee_id=row.employee_id, year=row.year, version=row.version, request_key=row.request_key,
                source_id=row.source_id, registration=row.registration, created_by=row.created_by)


def event_values(row):
    return dict(employee_id=row.employee_id, registration_id=row.registration_id, version=row.version,
                request_key=row.request_key, receipt_key=row.receipt_key, event=row.event, created_by=row.created_by)


def receipt_key(reference):
    return hashlib.sha256(reference.strip().encode()).hexdigest()


async def books_for(db, employee_id):
    rows = list((await db.scalars(select(AnnualRecoveryRegistration).where(AnnualRecoveryRegistration.employee_id==employee_id)
        .order_by(AnnualRecoveryRegistration.version).execution_options(populate_existing=True))).all())
    events = list((await db.scalars(select(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==employee_id)
        .order_by(AnnualRecoveryEvent.id).execution_options(populate_existing=True))).all())
    known = {r.id for r in rows}
    if any(e.registration_id not in known for e in events):
        raise AnnualPaymentError('年度收回历史的员工或原登记不一致，请核对原记录')
    states = []; requests = set(); receipts = set(); active_sources = set()
    for number, row in enumerate(rows, 1):
        value = row.registration
        if (row.version!=number or row.digest!=signed(registration_values(row)) or not isinstance(value, dict)
                or value.get('employee_id')!=employee_id or value.get('year')!=row.year
                or value.get('id')!=row.request_key or value.get('source_id')!=row.source_id
                or row.request_key in requests):
            raise AnnualPaymentError('年度收回登记无法完整核对，请联系HR检查')
        requests.add(row.request_key)
        selected = [e for e in events if e.registration_id==row.id]
        prior_events = []
        for index, event in enumerate(selected, 1):
            data = event.event
            if (event.version!=index or not isinstance(data, dict) or normalize_event(data,value)!=data
                    or event.request_key!=data.get('id')
                    or event.digest!=signed(event_values(event)) or event.request_key in requests):
                raise AnnualPaymentError('年度收回处理历史无法完整核对，请联系HR检查')
            expected_receipt = receipt_key(data.get('reference', '')) if data.get('action') in ('receipt', 'prior_refund') else None
            if event.receipt_key!=expected_receipt or (expected_receipt and expected_receipt in receipts):
                raise AnnualPaymentError('实际归还凭据无法核对或重复采用，请联系HR检查')
            if expected_receipt: receipts.add(expected_receipt)
            requests.add(event.request_key)
            if data['action'] in ('payroll_repayment','payroll_refund'):
                from app.services.annual_recovery_payroll import check_adoption
                await check_adoption(db,row,event,replay(value,prior_events))
            prior_events.append(data)
        state = replay(value, [e.event for e in selected])
        if state['status']!='cancelled':
            if row.source_id in active_sources:
                raise AnnualPaymentError('同一笔原年度款重复登记收回，请核对原记录')
            active_sources.add(row.source_id)
        states.append(dict(record_id=row.id, state=state))
    if receipts:
        used = await db.scalar(select(AnnualBalanceEvent.id).where(AnnualBalanceEvent.employee_id==employee_id,
            AnnualBalanceEvent.receipt_key.in_(receipts)).limit(1))
        if used: raise AnnualPaymentError('同一份归还凭据同时用于原待扣和年度收回，请核对原记录')
    return rows, events, states


async def preview_for(db, employee, year, *, include_zero=False):
    from app.api.annual_payments import _state
    from app.api.hr import _salary_profile_values
    from app.services.annual_payroll import canonical, checked_opening
    ledger = await history(db, employee.id, year)
    plans, profiles, _ = await _state(db, employee.id, year)
    opening = checked_opening(plans[-1].opening_balance, year) if plans else None
    legacy = list((await db.scalars(select(PayrollDetail.period).where(PayrollDetail.employee_id==employee.id,
        PayrollDetail.period.startswith(f'{year}-'), PayrollDetail.status.in_(['locked','adjusted']),
        PayrollDetail.annual_payroll_basis.is_(None)))).all())
    if ledger['rehire_date']:
        first_month = ledger['rehire_date'][:7]
        legacy = [month for month in legacy if month >= first_month]
        if opening and opening['through_period'] < first_month:
            opening = None
    if legacy and (not opening or opening['through_period']<max(legacy)):
        raise AnnualPaymentError('原年度旧工资尚未核对接续，不能按0登记多发款')
    from app.services.annual_opening_adoption import payroll_review, require_coverage
    await require_coverage(db, employee.id, year, opening,
                           start=ledger['rehire_date'][:7] if ledger['rehire_date'] else None)
    review = await payroll_review(db, plans[-1], opening) if opening else None
    evidence = {'opening_review': review} if review else {}
    projection = year_entitlement(employee, profiles, year)
    source_rows = [r for r in ledger['rows'] if r.period.startswith(f'{year}-') and r.concentrated_amount>0]
    token = signed(canonical(dict(employee_id=employee.id, year=year,
        policy='annual-recovery-source-year-v2',
        profiles=[_salary_profile_values(p) for p in profiles if p.id in {r['profile_id'] for r in projection['sources']}],
        projection=projection, opening=opening, **evidence,
        original=[dict(id=r.id, period=r.period, digest=getattr(r, 'recovery_digest', r.digest)) for r in source_rows])))
    sources = [dict(source_id=f'annual-record:{r.id}', period=r.period, amount=format(r.concentrated_amount,'.2f')) for r in source_rows]
    paid = ledger['paid']
    if review:
        # 同一任期同月核定只对应一笔来源。重核保留原编号，核对依据另行比较。
        paid += Decimal(review['paid_annual'])
        for month in review['months']:
            if ledger['rehire_date'] and month['period'] < ledger['rehire_date'][:7]:
                raise AnnualPaymentError('本次核对含返聘前的工资，请按任职日期分开核对。')
            sources.append(dict(source_id=f"opening:{ledger['rehire_event_id']}:{month['period']}", **month))
    choices = candidates(employee.id, year, format(projection['concentrated_total'],'.2f'),
        format(paid,'.2f'), token, sources,include_zero=include_zero)
    # 每份原工资只绑定截至该月份的已发来源；较晚月份正常发放不会使较早原工资失效。
    for choice in choices:
        choice['source_revision']=signed(canonical(dict(employee_id=employee.id,year=year,
            policy='annual-recovery-source-origin-v3',
            profiles=[_salary_profile_values(p) for p in profiles if p.id in {r['profile_id'] for r in projection['sources']}],
            projection=projection,opening=opening,source_id=choice['source_id'], **evidence,
            source_overpayment=choice['source_overpayment'],
            original=[dict(id=r.id,period=r.period,digest=getattr(r, 'recovery_digest', r.digest)) for r in source_rows if r.period<=choice['original_period']])))
    if review:
        ledger = dict(ledger, opening_through=opening['through_period'])
    return choices, token, ledger


async def state_for(db, employee, year):
    rows, events, books = await books_for(db, employee.id)
    all_choices, source_token, ledger = await preview_for(db, employee, year,include_zero=True)
    # 只按原工资归属区分任期。事后登记的还款日期不能改变原任期。
    from app.services.annual_recovery_payroll import current_books
    current_books((rows, events, books), ledger)
    prior = {f'annual-record:{wage.id}': old['rows'][-1].period
             for old in ledger['prior_terms'] for wage in old['rows']}
    for row in rows:
        if row.source_id.startswith('opening:') and not row.source_id.startswith(f"opening:{ledger['rehire_event_id']}:"):
            prior[row.source_id] = row.registration['original_period']
    choices=[c for c in all_choices if Decimal(c['source_overpayment'])>0]
    locked = list((await db.scalars(select(PayrollDetail.period).where(PayrollDetail.employee_id==employee.id,
        PayrollDetail.status.in_(['locked','adjusted'])))).all())
    latest = max(locked, default=None)
    # 原表已确认的月份也不能再安排收款。对外仍只展示系统实际锁定的月份。
    protected = max(filter(None, (latest, ledger.get('opening_through'))), default=None)
    token = signed(dict(employee_id=employee.id, year=year, source=source_token,
        **({'prior':prior, 'rehire': ledger['rehire_event_id']} if ledger['rehire_event_id'] else {}),
        registrations=[dict(id=r.id,digest=r.digest) for r in rows],
        events=[dict(id=e.id,digest=e.digest) for e in events], latest_locked=latest,
        wage_history=ledger['previous'], ordinary_review_events=ledger['review_events']))
    return dict(rows=rows, events=events, books=books, candidates=choices, source_token=source_token, prior=prior,
        configuration_token=token, latest_locked=latest, protected_through=protected, ledger=ledger, source_bases=all_choices)


async def ensure_unlocked(db, employee_id, period):
    locked = await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id==employee_id,
        PayrollDetail.period>=period, PayrollDetail.status.in_(['locked','adjusted'])).limit(1))
    if locked: raise AnnualPaymentError('处理月份或以后已有锁定工资，请选择尚未锁定的月份')


async def ensure_new_receipt(db, employee_id, reference):
    key = receipt_key(reference)
    for cls in (AnnualBalanceEvent, AnnualRecoveryEvent):
        if await db.scalar(select(cls.id).where(cls.employee_id==employee_id, cls.receipt_key==key).limit(1)):
            raise AnnualPaymentError('这份实际归还凭据已经用于待扣款或年度收回，不能重复登记')
    return key


def source_revision_for(value,state):
    entry=effective_registration(state)
    candidate=next((c for c in value['source_bases'] if c['source_id']==entry['source_id']),None)
    if candidate is None:return None
    # 旧版登记仍可按当时的整年依据核对；新登记和重新核定采用逐笔原工资依据。
    return value['source_token'] if entry['source_revision']==value['source_token'] else candidate['source_revision']
