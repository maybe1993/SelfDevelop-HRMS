"""W9 权限管理：角色-授权查询与分配。

用户指出的问题（2026-10-06）：超级管理员能看到员工中心入口，
纯员工账号却带着后台菜单——入口与权限模型不一致。

落地三层：
1. 权限种子（本迁移配套的 PERMISSION_CATALOG）：员工中心用
   portal:access 控制，没有该权限码的角色成员不显示员工中心，
   调 API 也被拒（服务端权威，前端只是体验层）。
2. 角色-授权 API：管理员可查/可改角色权限（audit 由 DB 记录）。
3. 登录时装载的 permission_codes 继续作为唯一判定来源。

is_super 拥有一切权限（判定在 Principal.has_permission），
但**超级管理员若未关联员工，员工中心页面会提示"未关联员工"
而非 403**——这是合理的：超管是后台管理者，不是员工自助用户。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.cache import get_redis
from app.core.session import invalidate_sessions_for_users
from app.models.system import Permission, Role, UserRole

router = APIRouter(prefix="/api/v1", tags=["rbac"])

# 权限清单（目录）。新增权限码在此登记，角色管理页从这里取。
PERMISSION_CATALOG: list[dict] = [
    {"code": "portal:access", "name": "员工中心访问", "group": "员工端",
     "description": "员工自助（考勤/申请/工资条/培训）的统一入口权限。"},
    {"code": "employee:read", "name": "查看员工", "group": "人事",
     "description": "查看花名册与员工档案。"},
    {"code": "employee:write", "name": "维护员工", "group": "人事",
     "description": "入职/转正/调动/离职等人事操作。"},
    {"code": "department:read", "name": "查看组织架构", "group": "组织",
     "description": "查看部门与岗位。"},
    {"code": "attendance:import", "name": "考勤导入", "group": "考勤",
     "description": "导入外部打卡数据。"},
    {"code": "attendance:calculate", "name": "考勤重算", "group": "考勤",
     "description": "触发考勤汇总重算。"},
    {"code": "payroll:read", "name": "查看薪资", "group": "薪资",
     "description": "查看薪资方案与算薪任务。"},
    {"code": "payroll:write", "name": "维护薪资方案", "group": "薪资",
     "description": "创建/修改/发布薪资方案。"},
    {"code": "payroll:calculate", "name": "算薪", "group": "薪资",
     "description": "执行试算。"},
    {"code": "payroll:lock", "name": "锁定工资", "group": "薪资",
     "description": "锁定算薪任务（不可逆）。"},
    {"code": "payroll:adjust", "name": "调整单", "group": "薪资",
     "description": "为已锁定工资追加补发/冲回。"},
    {"code": "payroll:issue_payslip", "name": "发放工资条", "group": "薪资",
     "description": "发放/批量发放工资条。"},
    {"code": "insurance:read", "name": "查看社保", "group": "社保",
     "description": "查看参保地政策与员工参保。"},
    {"code": "insurance:write", "name": "维护社保", "group": "社保",
     "description": "配置政策、建立/结束参保。"},
    {"code": "training:read", "name": "查看培训", "group": "培训",
     "description": "查看课程、计划与题库。"},
    {"code": "training:write", "name": "管理培训", "group": "培训",
     "description": "课程/计划/题库/组卷管理。"},
    {"code": "system:rbac", "name": "角色权限管理", "group": "系统",
     "description": "给角色分配权限码。"},
]


class GrantIn(BaseModel):
    permission_codes: list[str] = Field(min_length=0, max_length=100)


@router.get("/rbac/permissions", response_model=list[dict])
async def list_permission_catalog(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    """权限清单（目录 + 当前 DB 存量）。角色管理页数据源。"""
    if not principal.has_permission("system:rbac"):
        raise Forbidden("system:rbac")
    rows = (await db.execute(select(Permission).order_by(Permission.code))).scalars().all()
    existing = {p.code: p.id for p in rows}
    return [{
        "code": item["code"],
        "name": item["name"],
        "group": item["group"],
        "description": item["description"],
        "in_db": item["code"] in existing,
    } for item in PERMISSION_CATALOG]


@router.get("/rbac/roles", response_model=list[dict])
async def list_roles(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    """角色及各自已授权的权限码。"""
    if not principal.has_permission("system:rbac"):
        raise Forbidden("system:rbac")
    from sqlalchemy import text

    roles = (await db.execute(select(Role).order_by(Role.id))).scalars().all()
    # 一条 JOIN 取回 role -> permission codes
    from app.models.system import Permission as _P
    grants: dict[int, list[str]] = {}
    rows = (await db.execute(
        text("SELECT rp.role_id, p.code FROM role_permission rp "
             "JOIN permission p ON p.id = rp.permission_id")
    )).all()
    for role_id, code in rows:
        grants.setdefault(role_id, []).append(code)
    return [{
        "id": r.id, "code": r.code, "name": r.name,
        "is_super": r.is_super, "status": r.status,
        "permission_codes": sorted(grants.get(r.id, [])),
    } for r in roles]


@router.post("/rbac/roles/{role_id}/permissions", response_model=dict)
async def grant_role_permissions(
    role_id: int, payload: GrantIn,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """覆盖式设置角色权限（全量替换传入的权限码集合）。

    幂等：同一集合重复提交结果一致。
    目录外权限码拒绝——防手滑写错码导致角色静默失权。
    """
    if not principal.has_permission("system:rbac"):
        raise Forbidden("system:rbac")
    role = await db.get(Role, role_id)
    if role is None:
        raise NotFound("角色不存在")
    if role.is_super:
        raise NotFound(
            "超级管理员角色拥有一切权限，不需要也不应该配置权限码。"
        )

    catalog_codes = {item["code"] for item in PERMISSION_CATALOG}
    unknown = [c for c in payload.permission_codes if c not in catalog_codes]
    if unknown:
        raise NotFound(f"未知权限码：{unknown}。可用清单见 GET /rbac/permissions")

    from sqlalchemy import text

    await db.execute(
        text("DELETE FROM role_permission WHERE role_id = :r"), {"r": role_id})
    if payload.permission_codes:
        # 目录外已排除；DB 里补齐缺失权限行
        for code in payload.permission_codes:
            pid = (await db.execute(
                select(Permission.id).where(Permission.code == code)
            )).scalar_one_or_none()
            if pid is None:
                group = next(
                    (i["group"] for i in PERMISSION_CATALOG if i["code"] == code),
                    "其他",
                )
                name = next(
                    (i["name"] for i in PERMISSION_CATALOG if i["code"] == code),
                    code,
                )
                db.add(Permission(code=code, name=name, module=group))
                await db.flush()
                pid = (await db.execute(
                    select(Permission.id).where(Permission.code == code)
                )).scalar_one()
            await db.execute(
                text("INSERT INTO role_permission (role_id, permission_id) "
                     "VALUES (:r, :p) ON CONFLICT DO NOTHING"),
                {"r": role_id, "p": pid})
    await db.commit()

    # 服务端权威：会话里缓存了 permission_codes，授权变更必须即时生效。
    # 使该角色全部用户的现有会话失效，强制重新登录装载新权限。
    affected = (
        await db.execute(select(UserRole.user_id).where(UserRole.role_id == role_id))
    ).scalars().all()
    invalidated = await invalidate_sessions_for_users(get_redis(), affected)

    return {
        "role_id": role_id,
        "permission_codes": sorted(payload.permission_codes),
        "message": (
            f"角色「{role.name}」权限已更新为 {len(payload.permission_codes)} 项。"
            + (f"已强制下线 {invalidated} 个在线会话，重新登录后生效。" if invalidated else "相关用户重新登录后生效。")
        ),
    }
