"""按指定薪资档案回读合同依据，只沿已实际办理的调薪审批追溯。"""
from sqlalchemy import func, select

from app.api.auth import ApiError
from app.api.deps import NotFound
from app.models.hr import SalaryProfile
from app.models.salary_adjust_effect import SalaryAdjustApprovalEffect
from app.models.salary_contract_basis import SalaryContractBasis


async def disputed_profile_ids(db, employee_id, profile_ids):
    """返回本次实际采用且最近一次核对明确有差异的档案。调用方在锁工资前锁定员工后复核。"""
    ids = set(profile_ids)
    if not ids:
        return set()
    latest = select(SalaryContractBasis.profile_id.label('profile_id'),func.max(SalaryContractBasis.version).label('version')
        ).join(SalaryProfile,SalaryProfile.id==SalaryContractBasis.profile_id).where(
        SalaryProfile.employee_id==employee_id,SalaryContractBasis.profile_id.in_(ids)).group_by(SalaryContractBasis.profile_id).subquery()
    rows = await db.scalars(select(SalaryContractBasis.profile_id).join(latest,
        (SalaryContractBasis.profile_id==latest.c.profile_id) & (SalaryContractBasis.version==latest.c.version)
        ).where(SalaryContractBasis.agreed_monthly_salary != SalaryContractBasis.profile_monthly_salary))
    return set(rows.all())


def monthly(profile):
    return profile.monthly_salary is not None and (profile.monthly_salary>0 or profile.annual_salary is None)


async def source(db, employee_id, profile_id):
    profiles = list((await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id==employee_id)
        .order_by(SalaryProfile.effective_from, SalaryProfile.id).execution_options(populate_existing=True))).all())
    by_id = {p.id:p for p in profiles}
    if profile_id not in by_id:
        raise NotFound('薪资档案不存在或无权查看。')
    first = next((p for p in profiles if monthly(p)), None)
    links = dict((await db.execute(select(SalaryAdjustApprovalEffect.profile_id,SalaryAdjustApprovalEffect.source_profile_id)
        .where(SalaryAdjustApprovalEffect.employee_id==employee_id))).all())
    chain = []
    visited = set()
    current = profile_id
    while True:
        if current not in by_id or current in visited:
            raise ApiError('SALARY_BASIS_CHAIN_INVALID','原调薪依据暂时无法核对，请联系薪资专员。',409)
        visited.add(current)
        profile = by_id[current]
        chain.append({'profile_id':current,'effective_from':profile.effective_from.isoformat()})
        if current not in links:
            break
        current = links[current]
    root = by_id[current]
    history = list((await db.scalars(select(SalaryContractBasis).where(SalaryContractBasis.profile_id==root.id)
        .order_by(SalaryContractBasis.version.desc()))).all())
    eligible = bool(first and first.id==root.id or history)
    return root, chain, history, eligible


def view(row):
    match = row.agreed_monthly_salary==row.profile_monthly_salary
    contract = row.contract_snapshot or {}
    return dict(version=row.version,source_kind=row.source_kind,contract_id=row.contract_id,
        contract_no=contract.get('contract_no'),contract_version=row.contract_version,contract_start_date=contract.get('start_date'),
        contract_end_date=contract.get('end_date'),archive_no=row.archive_no,clause_location=row.clause_location,
        agreed_monthly_salary=str(row.agreed_monthly_salary),profile_monthly_salary=str(row.profile_monthly_salary),
        amount_matches=match,status='confirmed' if match else 'mismatch',verified_by=row.verified_by,
        verified_by_name=row.verified_by_name,verified_at=row.verified_at.isoformat())


def summary(profile_id,root,chain,history,eligible,can_write):
    items=[view(r) for r in history]
    return dict(profile_id=profile_id,root_profile_id=root.id,root_effective_from=root.effective_from.isoformat(),
        root_monthly_salary=str(root.monthly_salary) if monthly(root) else None,
        can_register=bool(eligible and can_write and profile_id==root.id),
        version=history[0].version if history else 0,status=items[0]['status'] if items else 'unrecorded',chain=chain,items=items)
