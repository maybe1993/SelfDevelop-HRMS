"""读取系统内旧工资原件供HR核对；不确认、不保存、不增加年度收入。

内部服务：调用方须先核对真实登录、工资读取/金额许可及员工范围。
只返回从数据库实际读取的原件，客户端不能提交月份、状态或金额替代原件。
"""
from collections import Counter
from copy import deepcopy
from decimal import Decimal
import hashlib
from hmac import compare_digest
import json

from sqlalchemy import and_, or_, select, true
from sqlalchemy.orm import aliased

from app.models.annual_payment import AnnualPayrollRecord
from app.models.payroll import PayrollAdjustment, PayrollCurrentDetail, PayrollDetail, PayrollDetailItem, PayrollTask
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.system import Employee
from app.services.annual_payment_ledger import check_basis, checked_period, signed
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.expr import ExpressionError
from app.services.payroll_calc import collect_references

POLICY = 'annual-opening-native-read-v1'


class NativeOpeningSourceError(ValueError):
    pass


def _snapshot(row):
    if row is None:
        return None
    return json.loads(json.dumps({column.name: deepcopy(getattr(row, column.name))
        for column in row.__table__.columns}, default=str, ensure_ascii=False, allow_nan=False))


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _task_snapshot(row):
    value = _snapshot(row)
    if value is None:
        return None
    # 多人工资任务的总额不是本员工原件，不能随个人来源返回其他人的汇总。
    return {key: value[key] for key in ('id', 'scheme_id', 'period', 'status', 'rule_version',
        'rule_snapshot', 'locked_at', 'created_at', 'updated_at')}


def _issue(code, message):
    return {'code': code, 'message': message}


def _formula_items(items, task_snapshot, rule_version, relock=None):
    """只分析锁定时原公式；名称、现行方案或净额不能证明年度收入。"""
    issues = []
    try:
        if relock is None:
            rule = json.loads(task_snapshot) if isinstance(task_snapshot, str) else None
            definitions = rule['items']
        else:
            definitions = relock['calculation']['items']
            rule_version = relock['calculation'].get('scheme_version', rule_version)
        if not isinstance(definitions, list) or len(definitions) != len(items):
            raise ValueError()
        by_code = {row['code']: row for row in definitions}
        if len(by_code) != len(definitions) or len({row['item_code'] for row in items}) != len(items):
            raise ValueError()
        for row in items:
            source = by_code[row['item_code']]
            if (source['name'] != row['item_name'] or source['formula'] != row['formula_used']
                    or source['item_type'] != row['item_type'] or row['rule_version'] != rule_version):
                raise ValueError()
    except (ValueError, KeyError, TypeError):
        issues.append(_issue('FORMULA_SNAPSHOT_INCOMPLETE', '原工资项目和当时的公式快照无法完整对应，请补原细项依据'))
    references = {}
    for row in items:
        try:
            if not isinstance(row['formula_used'], str) or not row['formula_used'].strip():
                raise ValueError()
            references[row['item_code']] = collect_references(row['formula_used'])
        except (ValueError, TypeError, ExpressionError):
            # 只处理原公式解析错误，不运行公式，不吞数据库或其他程序错误。
            references[row['item_code']] = None
    annual_codes = {row['item_code'] for row in items
                    if references[row['item_code']] and 'annual_payment' in references[row['item_code']]}
    for _ in items:
        for code, refs in references.items():
            if refs and refs & annual_codes:
                annual_codes.add(code)
    result = []
    for row in items:
        value = deepcopy(row)
        value['item_key'] = f'payroll-detail-item:{row["id"]}'
        if row['item_type'] != 'income':
            classification = 'not_income'
            message = '原扣款或统计项目保留供核对，不作为年度税前收入'
        elif isinstance(row['formula_used'], str) and row['formula_used'].strip() == 'annual_payment' and not issues:
            classification = 'annual_candidate'
            message = '原收入项目单列年度集中发放，仍需HR确认并核对是否已采用'
        elif row['item_code'] in annual_codes:
            classification = 'original_detail_required'
            message = '原公式混合或再次引用年度款，请补原细项，不把整项当作年度收入'
        elif references[row['item_code']] is None or issues:
            classification = 'original_detail_required'
            message = '原公式或项目依据不齐，请补原细项后核对'
        else:
            classification = 'hr_review_required'
            message = '仅凭这项原公式不能确认有无年度款，请核对原细项；无年度款也须明确确认'
        value.update(classification=classification, message=message)
        result.append(value)
    if not items:
        issues.append(_issue('INCOME_ITEMS_MISSING', '原工资没有可读取的收入细项，不能按没有年度款处理'))
    return result, issues


def _checked_relocks(groups, current_id, locks):
    """核对同一批次的完整版本链。损坏时保留全部原件，暂停采用。"""
    ordered = sorted(groups, key=lambda group: group['detail']['revision_no'])
    first = ordered[0]['detail']
    if (first['revision_no'] != 1 or first['original_detail_id'] is not None
            or current_id != ordered[-1]['detail']['id'] or len(locks) != len(ordered) - 1):
        return None
    if not locks:
        return {}

    by_replacement = {revision.replacement_detail_id: (revision, trial) for revision, trial in locks.values()}
    snapshots = {}
    try:
        for number, group in enumerate(ordered, 1):
            detail, task = group['detail'], group['task']
            if (not task or task['status'] != 'locked' or detail['status'] not in ('locked', 'adjusted')
                    or detail['period'] != first['period'] or detail['period'] != task['period']
                    or detail['revision_no'] != number):
                return None
            annual = detail['annual_payroll_basis']
            if (annual is not None) != (first['annual_payroll_basis'] is not None):
                return None
            if annual is not None:
                check_basis(annual)
                if (annual['employee_id'] != detail['employee_id'] or annual['period'] != detail['period']
                        or any(Decimal(annual['sources']['result'][field]) != Decimal(detail[field])
                               for field in ('gross_pay', 'tax', 'net_pay', 'si_employee', 'hf_employee', 'taxable_income'))):
                    return None
                if number == 1:
                    origin, = group['adoptions'].values()
                    if not _adoption(origin, detail, task)['snapshot_matches']:
                        return None
                elif group['adoptions']:
                    return None
            elif group['adoptions']:
                return None
            if number == 1:
                continue
            previous = ordered[number - 2]['detail']
            revision, trial = by_replacement[detail['id']]
            if (detail['original_detail_id'] != previous['id'] or revision.original_detail_id != previous['id']
                    or revision.revision_no != number or str(revision.locked_at) != detail['locked_at']
                    or trial is None or trial.revision_id != revision.id or trial.id != revision.saved_trial_id):
                return None
            snapshot = trial.snapshot
            if (not compare_digest(signed(snapshot), trial.calculation_ref)
                    or snapshot['policy'] != 'payroll-reopen-trial-v1' or snapshot['revision_id'] != revision.id
                    or snapshot['task_id'] != task['id'] or snapshot['scheme_id'] != task['scheme_id']):
                return None
            if annual is not None:
                from app.services.payroll_reopen_annual import retained
                if (snapshot['calculation']['annual_basis'] != annual
                        or annual['sources']['reopened_from'] != previous['annual_payroll_basis']['digest']
                        or annual['sources']['context']['reopen_anchor'] != origin['id']
                        or annual['previous'] != first['annual_payroll_basis']['previous']
                        or retained(annual) != retained(first['annual_payroll_basis'])):
                    return None
            summary = snapshot['summary']
            if (summary['original_detail_id'] != previous['id'] or summary['employee_id'] != detail['employee_id']
                    or summary['period'] != detail['period'] or snapshot['draft_tax_snapshot'] != detail['tax_snapshot']
                    or snapshot['original_tax_snapshot'] != previous['tax_snapshot']):
                return None
            if any(Decimal(summary['proposed'][key]) != Decimal(detail[key])
                   or Decimal(summary['original'][key]) != Decimal(previous[key])
                   for key in ('gross_pay', 'tax', 'net_pay', 'si_employee', 'hf_employee')):
                return None
            proposed = Counter((row['name'], row['item_type'], Decimal(row['amount'])) for row in summary['items'])
            stored = Counter((row['item_name'], row['item_type'], Decimal(row['amount']))
                             for row in group['items'].values())
            if proposed != stored:
                return None
            snapshots[detail['id']] = (snapshot, trial.calculation_ref)
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None
    return snapshots


def _adoption(row, detail, task):
    if row['employee_id'] != detail['employee_id']:
        return {'id': row['id'], 'detail_id': row['detail_id'], 'snapshot_matches': False,
                'message': '原年度采用的员工关联不一致，请核对原记录'}
    matches = False
    try:
        check_basis(row['basis'])
        proof = row['basis']
        matches = (row['digest'] == proof['digest'] and proof == detail['annual_payroll_basis']
            and row['period'] == detail['period'] == task['period']
            and proof['employee_id'] == detail['employee_id'] and proof['period'] == detail['period']
            and Decimal(proof['concentrated_amount']) == Decimal(row['concentrated_amount'])
            and Decimal(proof['incurred_deductions']) == Decimal(row['incurred_deductions'])
            and Decimal(proof['settlement']['applied']) == Decimal(row['applied_deductions'])
            and Decimal(proof['settlement']['carry']) == Decimal(row['carry_balance']))
    except (AnnualPaymentError, ValueError, KeyError, TypeError, ArithmeticError):
        pass
    return {**row, 'snapshot_matches': matches,
            'message': '这份工资已有年度采用记录，不能再次归入旧期初来源' if matches else '原年度采用与工资无法对应，请核对原记录'}


async def read_native_opening_wages(db, employee_id, year, through_period):
    """读取完整候选；不接受项目金额、HR确认或客户端自报的锁定状态。

    需干净的调用方事务；不flush/commit/改记录。源关系用同一SELECT读取，
    返回内容摘要供后续同一保存操作重新读取核对，不能当成永久有效凭据。
    """
    if type(employee_id) is not int or employee_id <= 0 or type(year) is not int or not 1900 <= year <= 9998:
        raise NativeOpeningSourceError('请选择有效的员工和年度')
    try:
        checked_period(through_period)
    except AnnualPaymentError as exc:
        raise NativeOpeningSourceError('接续月份无效，请重新核对') from exc
    if not (through_period.startswith(f'{year}-') or through_period == f'{year - 1}-12'):
        raise NativeOpeningSourceError('接续月份应为本年或上年12月')
    if db.new or db.dirty or db.deleted:
        raise NativeOpeningSourceError('请先完成本次资料修改，再读取原工资；本次没有保存或丢弃修改')
    if await db.scalar(select(Employee.id).where(Employee.id == employee_id)) is None:
        raise NativeOpeningSourceError('员工不存在或无权访问')
    # 同一语句读取所有原关系，避免把调整前后的不同数据库时点拼成一份原件。
    # 每份工资至多对应一份年度款，按唯一索引逐份读取。OFFSET 0 不丢行，
    # 让 PostgreSQL 保留关联子查询，避免把各项、调整单和年度款的行数相乘估算。
    annual = aliased(AnnualPayrollRecord, select(AnnualPayrollRecord)
        .where(AnnualPayrollRecord.detail_id == PayrollDetail.id)
        .correlate(PayrollDetail).offset(0).lateral())
    query = (select(PayrollDetail, PayrollTask, PayrollDetailItem, PayrollAdjustment, annual,
                    PayrollCurrentDetail.detail_id, PayrollReopenRevision, PayrollReopenTrial)
        .select_from(PayrollDetail)
        .outerjoin(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
        .outerjoin(PayrollDetailItem, PayrollDetailItem.detail_id == PayrollDetail.id)
        .outerjoin(PayrollAdjustment, PayrollAdjustment.detail_id == PayrollDetail.id)
        .outerjoin(annual, true())
        .outerjoin(PayrollCurrentDetail, and_(PayrollCurrentDetail.task_id == PayrollDetail.task_id,
                                             PayrollCurrentDetail.employee_id == PayrollDetail.employee_id))
        .outerjoin(PayrollReopenRevision, and_(PayrollReopenRevision.review_status == 'locked',
            or_(PayrollReopenRevision.original_detail_id == PayrollDetail.id,
                PayrollReopenRevision.replacement_detail_id == PayrollDetail.id)))
        .outerjoin(PayrollReopenTrial, PayrollReopenTrial.id == PayrollReopenRevision.saved_trial_id)
        .where(PayrollDetail.employee_id == employee_id,
               or_(PayrollDetail.period.startswith(f'{year}-'), PayrollTask.period.startswith(f'{year}-')))
        .order_by(PayrollDetail.period, PayrollDetail.id, PayrollDetailItem.id, PayrollAdjustment.id)
        .execution_options(populate_existing=True))
    grouped, batches = {}, {}
    for detail, task, item, adjustment, record, current_id, revision, trial in (await db.execute(query)).all():
        batch = batches.setdefault(detail.task_id, dict(groups=[], current=current_id, locks={}))
        if detail.id not in grouped:
            grouped[detail.id] = dict(detail=_snapshot(detail), task=_task_snapshot(task),
                items={}, adjustments={}, adoptions={})
            batch['groups'].append(grouped[detail.id])
        if revision is not None:
            batch['locks'][revision.id] = (revision, trial)
        group = grouped[detail.id]
        for name, row in (('items', item), ('adjustments', adjustment), ('adoptions', record)):
            if row is not None and row.id not in group[name]:
                group[name][row.id] = _snapshot(row)
    relocks = {task_id: _checked_relocks(batch['groups'], batch['current'], batch['locks'])
               for task_id, batch in batches.items()}
    wages, excluded = [], []
    for group in grouped.values():
        detail, task = group['detail'], group['task']
        issues = []
        try:
            checked_period(detail['period'])
        except AnnualPaymentError:
            issues.append(_issue('INVALID_ORIGINAL_PERIOD', '原工资月份无效，请补原月份依据'))
        # 批次或明细任一月份落在核对范围内，必须报告两侧不一致，不能把原工资漏掉。
        periods = [detail['period']] + ([task['period']] if task else [])
        if not issues and not any(month.startswith(f'{year}-') and month <= through_period for month in periods):
            continue
        if detail['status'] == 'draft' and task and task['status'] != 'locked':
            excluded.append(dict(detail_id=detail['id'], task_id=detail['task_id'], period=detail['period'],
                reason='NOT_LOCKED', message='此工资尚未锁定，不能作为已发来源'))
            continue
        if not task or task['status'] != 'locked' or detail['status'] not in ('locked', 'adjusted'):
            issues.append(_issue('LOCK_STATE_MISMATCH', '原工资任务或明细尚未锁定，不能作为已发来源'))
        if task and task['period'] != detail['period']:
            issues.append(_issue('TASK_PERIOD_MISMATCH', '原工资任务和明细月份不一致，请核对原记录'))
        chain = relocks[detail['task_id']]
        current_id = batches[detail['task_id']]['current']
        replaced_by = current_id if chain and detail['id'] != current_id else None
        relock, calculation_ref = chain.get(detail['id'], (None, None)) if chain else (None, None)
        if chain is None:
            issues.append(_issue('ORIGINAL_WAGE_LINK_REQUIRES_REVIEW', '当前工资与原明细或重新锁定记录无法完整对应，请先核对'))
        items, item_issues = _formula_items(list(group['items'].values()),
            task['rule_snapshot'] if task else None, task['rule_version'] if task else None,
            relock=relock)
        issues.extend(item_issues)
        if any(row['classification'] == 'original_detail_required' for row in items):
            issues.append(_issue('ORIGINAL_INCOME_DETAIL_REQUIRED', '部分原收入项目无法单独确认，请补齐原细项后核对整份工资'))
        if sum((Decimal(row['amount']) for row in items if row['item_type'] == 'income'), Decimal(0)) != Decimal(detail['gross_pay']):
            issues.append(_issue('INCOME_TOTAL_MISMATCH', '原收入分项与原工资应发合计不一致，请补齐原细项'))
        adoptions = [_adoption(row, detail, task or {}) for row in group['adoptions'].values()]
        if any(not row['snapshot_matches'] for row in adoptions):
            issues.append(_issue('ANNUAL_ADOPTION_MISMATCH', '原年度采用与本份工资无法完整对应，请核对原记录'))
        # 修订沿用第一份工资的年度登记，不能再造一笔登记或列为可选期初。
        prior_annual_id = None
        if relock is not None and detail['annual_payroll_basis'] is not None:
            prior_annual_id = detail['annual_payroll_basis']['sources']['context']['reopen_anchor']
        if detail['annual_payroll_basis'] is not None and not adoptions and prior_annual_id is None:
            issues.append(_issue('ANNUAL_ADOPTION_MISSING', '原工资有年度依据却没有对应采用记录，不自动补写或按旧工资采用'))
        tax_values = {key: detail[key] for key in ('tax', 'si_employee', 'hf_employee', 'taxable_income', 'tax_snapshot')}
        if not isinstance(detail['tax_snapshot'], dict) or not detail['tax_snapshot']:
            issues.append(_issue('ORIGINAL_TAX_BASIS_MISSING', '原税费核对依据缺失，请补原税款和个人缴费资料'))
        if any(Decimal(detail[key]) < 0 for key in ('tax', 'si_employee', 'hf_employee')):
            issues.append(_issue('ORIGINAL_TAX_REQUIRES_REVIEW', '原税费含需单独核对的负数，请保留原记录并补核对依据'))
        adoption_snapshots = [row if row['employee_id'] == employee_id else dict(
            id=row['id'], detail_id=row['detail_id'], employee_link_matches=False, original_digest=_digest(row))
            for row in group['adoptions'].values()]
        raw = dict(task=task, detail=detail, items=list(group['items'].values()),
                   adjustments=list(group['adjustments'].values()), annual_adoptions=adoption_snapshots)
        if calculation_ref is not None:
            raw['relock_calculation_ref'] = calculation_ref
        candidates = [row for row in items if row['classification'] == 'annual_candidate']
        blocked = bool(issues or adoptions or replaced_by is not None or prior_annual_id is not None)
        wages.append(dict(detail_id=detail['id'], task_id=detail['task_id'], employee_id=employee_id,
            period=detail['period'], original_identity=dict(system='hrms-native',
                employee_key=f'employee:{employee_id}', wage_key=f'payroll-detail:{detail["id"]}'),
            original_wage_digest=_digest(raw), native_snapshot_digest=_digest(raw), snapshot=raw,
            original_tax=dict(income_tax=detail['tax'], si_employee=detail['si_employee'], hf_employee=detail['hf_employee'],
                reference=f'payroll-detail:{detail["id"]}:original-tax', digest=_digest(tax_values)),
            items=items, annual_adoptions=adoptions, issues=issues,
            can_select_for_opening=not blocked,
            annual_item_candidate_ids=[row['id'] for row in candidates] if not blocked else [],
            candidate_annual_amount=format(sum((Decimal(row['amount']) for row in candidates), Decimal(0)), '.2f') if candidates and not blocked else None,
            no_annual_income=None,
            can_confirm_no_annual_income=not blocked and not candidates and not any(
                row['classification'] == 'original_detail_required' for row in items),
            message='已有年度采用，不重复归入旧期初' if adoptions else '请逐项核对收入，确认有没有年度款。'))
        if prior_annual_id is not None:
            wages[-1].update(prior_annual_id=prior_annual_id,
                message='这份新工资已沿用原单的年度登记，接续旧工资时不用再计入。')
        if replaced_by is not None:
            wages[-1].update(replaced_by=replaced_by, message=f'此版本作为历史原件保留，当前使用工资单 {replaced_by} 核对')
    value = dict(policy=POLICY, employee_id=employee_id, year=year, through_period=through_period,
        status='NEEDS_REVIEW' if any(row['issues'] for row in wages) else 'REVIEW_REQUIRED',
        wages=wages, excluded_wages=excluded, read_only=True, confirmation_saved=False)
    value['revision'] = _digest(value)
    return value
