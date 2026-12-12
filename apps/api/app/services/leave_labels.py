"""为已按人员范围和步骤权限筛选后的假别补上显示名称。"""
from sqlalchemy import select

from app.models.attendance import LeaveType

LEAVE_TYPES: dict[str, str] = {
    "sick": "病假", "personal": "事假", "annual": "年假",
    "marriage": "婚假", "maternity": "产假", "paternity": "陪产假",
    "bereavement": "丧假", "injury": "工伤假",
}


async def visible_leave_names(db, keys: set[str]) -> dict[str, str]:
    """只查询有权查看的记录涉及的假别，包括已停用的自定义假别。"""
    if not keys:
        return {}
    names = dict((await db.execute(select(LeaveType.key, LeaveType.name).where(
        LeaveType.key.in_(keys)))).all())
    return {key: names.get(key) or LEAVE_TYPES.get(key, "假别待核对") for key in sorted(keys)}


async def attach_approval_leave_labels(db, rows):
    # 不读取原申请。只在最终可见表单含有完整假别时补名称，保留原单代码。
    visible = []
    for row in rows:
        if row.get("business_type") not in ("leave", "compensatory"):
            continue
        for part in (row, *row.get("pending_nodes", [])):
            key = (part.get("form") or {}).get("leave_type")
            if isinstance(key, str) and key and "*" not in key:
                visible.append((part, key))
    names = await visible_leave_names(db, {key for _, key in visible})
    for part, key in visible:
        part["leave_type_label"] = names[key]
