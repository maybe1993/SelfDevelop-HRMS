"""查询同一份合同的实际办理记录。"""
from sqlalchemy import func, literal, or_, select, union_all

from app.models.contract_effect import ContractApprovalEffect as Approval, ContractManualChange as Manual
from app.services.field_visibility import display_value, field_mode


async def read_history(db, contract, principal, page, page_size):
    approvals = select(
        Approval.instance_id.label('ordering_id'), Approval.operation, literal('approval').label('source'),
        Approval.created_at, Approval.before_terms, Approval.after_terms,
    ).where(Approval.employee_id == contract.employee_id,
            or_(Approval.source_contract_id == contract.id, Approval.result_contract_id == contract.id))
    direct = select(Manual.id, literal('amend'), literal('manual'), Manual.created_at,
                    Manual.before_terms, Manual.after_terms).where(Manual.contract_id == contract.id)
    history = union_all(approvals, direct).subquery()
    total = await db.scalar(select(func.count()).select_from(history))
    rows = (await db.execute(select(history).order_by(history.c.created_at.desc(), history.c.source,
        history.c.ordering_id.desc()).offset((page - 1) * page_size).limit(page_size))).mappings()
    mode = field_mode(principal, 'employee:view_other_sensitive', 'personnel')

    def visible(terms):
        if terms is None or 'remark' not in terms:
            return terms
        return {**terms, 'remark': display_value(terms['remark'], mode)}

    return {'total': total, 'page': page, 'page_size': page_size, 'items': [
        {'source': row['source'], 'operation': row['operation'], 'created_at': row['created_at'],
         'before_terms': visible(row['before_terms']), 'after_terms': visible(row['after_terms'])} for row in rows]}
