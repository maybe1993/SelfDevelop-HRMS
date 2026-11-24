"""外出与出差执行范围双向互斥，草稿不占用，暂停范围仍保留。"""
async def reject_other(db, kind, row):
    from app.services import outing_execution, trip_execution
    other = trip_execution if kind == 'outing' else outing_execution
    rows, _, latest = await other.load(db)
    for candidate, _ in other.current(rows, latest):
        if (set(row.employee_ids) & set(candidate.employee_ids)
                and row.start_date <= candidate.end_date and row.end_date >= candidate.start_date):
            raise ValueError('同一员工和日期已有另一类公出计时方案（含暂停范围），外出与出差首批不能同时启用或跨类型接替')
