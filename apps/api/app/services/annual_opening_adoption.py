"""按员工和月份选择原工资，核对本次确认与以后计算采用的依据。"""
from decimal import Decimal

from uuid import UUID

from sqlalchemy import select, text

from app.models.payroll import PayrollDetail
from app.models.payroll_source_document import PayrollSourceDocument
from app.services.annual_payment_projection import AnnualPaymentError

from app.services import legacy_payroll_sources as legacy
from app.services.annual_opening_source_review import OpeningSourceReviewError
from app.services.legacy_payroll_document_links import external_wage_document_history


async def choose(db, native_periods, refs, external):
    """保留全部外部版本供追溯，仅用有原件且系统没有工资的月份。"""
    rows = external['historical_wages']
    if len(rows) != len(refs):
        raise OpeningSourceReviewError('历史工资份数有变化，请重新核对。')
    months, selected, links = {}, [], []
    pending = False
    uploaders = set()
    owners = []
    for ref, wage in zip(refs, rows, strict=True):
        period = wage['period']
        skip = period in native_periods
        month = months.setdefault(period, dict(period=period, amount=Decimal(0), wage_count=0,
            source='system_preferred' if skip else 'external'))
        month['wage_count'] += 1
        if skip:
            continue
        result = await external_wage_document_history(db, wage_version_id=ref['version_id'])
        if (not result['current_for_review'] or result['period'] != period
                or result['source_digest'] != ref['digest'] or result['employee_id'] != wage['employee_id']):
            pending = True
            continue
        link = result['versions'][-1]
        # 一份文件可有多次上传记录。只认当前关联的那次上传，不按相同文件内容推断。
        uploader = await db.scalar(select(PayrollSourceDocument.created_by).where(
            PayrollSourceDocument.id == UUID(link['document_id']),
            PayrollSourceDocument.blob_digest == link['document_digest']))
        if uploader is None:
            pending = True
            continue
        uploaders.add(uploader)
        owners.append(dict(version_id=ref['version_id'], period=period, user_id=uploader))
        links.append(dict(version_id=ref['version_id'], link_id=link['id'], digest=link['digest']))
        selected.append(wage)
        month['amount'] += sum(Decimal(item['amount']) for item in wage['items'])
    values = [dict(row, amount=format(row['amount'], '.2f')) for _, row in sorted(months.items())]
    return dict(pending=pending, uploaders=uploaders, months=values,
                owners=sorted(owners, key=lambda r:r['version_id']), links=sorted(links, key=lambda r:r['version_id']),
                bundle=legacy._bundle(selected))


async def selection(db, native, refs, *, current=True):
    if not refs:
        return await choose(db, set(), [], legacy._bundle([]))
    external, _ = await legacy.historical_sources_by_reference(db, native['employee_id'], native['year'],
        native['through_period'], refs, require_current=current)
    return await choose(db, {w['period'] for w in native['wages']}, refs, external)


async def external_months(db, employee_id, year, *, start=None, end=None):
    """已登记但系统无原工资的月份。先锁定来源，避免保存期间漏掉刚导入的工资。"""
    if not await db.scalar(text('SELECT pg_try_advisory_xact_lock_shared(:key)'), {'key':legacy.LOCK_KEY}):
        raise AnnualPaymentError('历史工资正在更新，请稍后重新核对。')
    try:
        rows = await legacy.historical_wages_for_review(db, employee_id, year, end or f'{year}-12')
    except legacy.LegacyPayrollSourceError as exc:
        raise AnnualPaymentError('原表与员工的对应关系需要核对，请先检查历史工资。') from exc
    periods = {row['period'] for row in rows if not start or row['period'] >= start}
    if not periods:
        return set()
    system = await db.scalars(select(PayrollDetail.period).where(PayrollDetail.employee_id == employee_id,
        PayrollDetail.status.in_(['locked', 'adjusted']), PayrollDetail.period.in_(periods)))
    return periods.difference(system)


async def require_coverage(db, employee_id, year, opening, *, start=None, end=None):
    periods = await external_months(db, employee_id, year, start=start, end=end)
    if periods and (not opening or opening['through_period'] < max(periods)):
        raise AnnualPaymentError(f'{max(periods)} 有系统工资未覆盖的原表，请先补齐年度发放计划并逐月确认。')


async def payroll_review(db, plan, opening):
    """已确认的历史合计只通过原计划计一次，核对版本随试算、锁定凭据留存。"""
    from app.services import annual_opening_review_store as store
    from app.services.annual_opening_native_sources import NativeOpeningSourceError

    if not opening or not opening['through_period'].startswith(f'{plan.year}-'):
        return None
    # 算薪已占用员工记录，不能反向等待正在登记历史工资的操作。
    if not await db.scalar(text('SELECT pg_try_advisory_xact_lock_shared(:key)'), {'key':legacy.LOCK_KEY}):
        raise AnnualPaymentError('历史工资正在更新，请稍后重新试算。')
    try:
        rows = await store.review_history(db, plan.employee_id, plan.year)
        adopted = [row for row in rows if row.sources.get('adoption')]
        if not adopted:
            raise AnnualPaymentError('请薪资专员先逐月核对历史工资，确认后再试算。')
        row = rows[-1]
        if store.awaiting_uploaders(row):
            raise AnnualPaymentError('还有原表未确认，请等各位上传人确认本人上传的原表后再试算。')
        if (row.id != adopted[-1].id or row.sources['normalized']['opening_anchor'] != opening
                or not (await store.source_status(db, row))['sources_current']):
            raise AnnualPaymentError('原工资、原表或接续金额已变化，请薪资专员重新逐月确认。')
        summary = row.sources['normalized']
        return dict(review_id=row.id, digest=row.digest, paid_annual=summary['paid_annual'],
                    months=[dict(period=m['period'], amount=m['amount']) for m in summary['months']])
    except (store.OpeningReviewStoreError, NativeOpeningSourceError, OpeningSourceReviewError,
            legacy.LegacyPayrollSourceError) as exc:
        raise AnnualPaymentError('无法核对历史工资，请薪资专员检查原表和逐月确认记录。') from exc
