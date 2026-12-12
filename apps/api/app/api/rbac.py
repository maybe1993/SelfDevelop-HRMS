"""W10 权限管理补全：角色 CRUD / 用户管理 / 数据权限 / 权限目录。

2026-10-06 用户反馈落地：
- P1 权限码目录补全：API 实际校验用到的权限码全部入目录
  （此前 attendance:read/write、department:create/update、salary:write
  被 API 校验却不在目录里，角色管理页无法授予，授权后接口依然 403）。
- P2 权限管理完善：
  - 角色：新增/改名/停用（超级管理员角色拒绝一切写操作）
  - 用户：建号（初始密码）/ 关联员工 / 分配角色 / 重置密码 / 启停
  - 数据权限：角色 data_scope_type（self/dept/dept_and_children/company）
- P5 账号与花名册匹配：批量"为无账号员工生成账号"，用户名=工号，
  display_name=姓名，首登强制改密。
- 会话即时失效：授权/用户变更后强制相关用户重新登录装载新权限。
"""
from __future__ import annotations

import re
import hashlib
import json

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound, Unauthenticated
from app.api.auth import ApiError
from app.core.cache import get_redis
from app.core.security import hash_password
from app.models.password_policy import PasswordPolicy
from app.services.password_policy import check_password, lock_policy, read_policy
from app.core.login_access import current_login, bump_session_versions, clean_user_sessions as invalidate_sessions_for_users
from app.models.system import DataScopeRule, Department, Employee, Permission, Role, User, UserRole

router = APIRouter(prefix="/api/v1", tags=["rbac"])

# 权限清单（目录）。新增权限码在此登记，角色管理页从这里取。
# 约定：与各 API 的 has_permission(...) 校验码一一对应，缺一个 = 该功能无法授权。
PERMISSION_CATALOG: list[dict] = [
    {"code": "portal:access", "name": "员工中心访问", "group": "员工端",
     "description": "员工自助（考勤/申请/工资条/培训）的统一入口权限。"},
    {"code": "employee:read", "name": "查看员工", "group": "人事",
     "description": "查看花名册与员工档案。"},
    {"code": "employee:write", "name": "维护员工", "group": "人事",
     "description": "入职/转正/调动/离职等人事操作。"},
    {"code": "employee:secondment_manage", "name": "管理员工借调", "group": "人事",
     "description": "在同时负责原部门和借入部门时，登记和取消员工借调。"},
    {"code": "payroll:bank_account_manage", "name": "维护工资收款资料", "group": "薪资",
     "description": "为负责的员工登记或更换收款账号，同时需要查看工资和完整查看收款账号的权限。"},
    {"code": "payroll:tax_export", "name": "导出个税申报资料", "group": "薪资",
     "description": "仅导出负责员工的已锁工资个税资料，还需查看薪资和工资金额权限。"},
    {"code": "insurance:declaration_export", "name": "导出社保申报资料", "group": "社保",
     "description": "仅导出负责员工已锁工资采用的社保和公积金资料，还需查看社保及个人参保基数和金额权限。"},
    {"code": "payroll:bank_export", "name": "导出银行代发文件", "group": "薪资",
     "description": "从已锁定工资导出整批代发明细和查看导出记录，须负责整批员工并可完整查看工资和收款账号。"},
    {"code": "payroll:sick_leave_rule_manage", "name": "维护病假工资地区规则", "group": "薪资",
     "description": "设置参保地、工龄、病假时长和生效日期对应的支付比例。须有查看工资权限和全公司管理范围。"},
    {"code": "payroll:sick_leave_assess", "name": "核定员工病假工资依据", "group": "薪资",
     "description": "为负责的员工核定工龄和病假工资基数。须有查看工资和完整查看工资金额的权限。"},
    {"code": "attendance:schedule_export", "name": "导出员工排班", "group": "考勤",
     "description": "导出所选月份已生效的排班，按每天负责的员工范围核对。同时需要查看考勤权限。"},
    {"code": "employee:roster_export", "name": "导出人事花名册", "group": "人事",
     "description": "导出当前筛选范围内的员工，表内只显示本人有权查看的内容。同时需要查看员工权限。"},
    {"code": "employee:contract_attachment_read", "name": "查看合同原件", "group": "人事",
     "description": "在负责的人员范围内查阅已签署的合同原件。"},
    {"code": "employee:contract_attachment_upload", "name": "上传合同原件", "group": "人事",
     "description": "将已签署的合同原件存入对应员工的合同档案。"},
    {"code": "employee:personnel_attachment_read", "name": "查看人事档案附件", "group": "人事",
     "description": "在负责的人员范围内查看和下载档案附件，同时需要完整查看相应敏感人员资料。"},
    {"code": "employee:personnel_attachment_upload", "name": "上传人事档案附件", "group": "人事",
     "description": "将附件存入负责的人员档案。须同时有查看附件和维护员工权限，可逐份选择是否给员工本人看。"},
    {"code": "employee:contract_alert_receive", "name": "接收合同到期提醒", "group": "人事",
     "description": "提醒本人负责的员工合同即将到期，同时需要查看员工权限。"},
    {"code": "employee:contract_alert_manage", "name": "设置合同到期提醒", "group": "人事",
     "description": "开关全公司的合同到期提醒、设置提前天数，同时需要查看员工权限。"},
    {"code": "department:read", "name": "查看组织架构", "group": "组织",
     "description": "查看部门与岗位。"},
    {"code": "department:create", "name": "新增部门", "group": "组织",
     "description": "新增部门节点。"},
    {"code": "department:update", "name": "维护部门", "group": "组织",
     "description": "改名/移动/停用部门。"},
    {"code": "attendance:read", "name": "查看考勤", "group": "考勤",
     "description": "查看负责员工的排班、班次和考勤结果。日报可见请假总时长，查看具体请假记录还需勾选“查看请假”。"},
    {"code": "attendance:write", "name": "维护排班", "group": "考勤",
     "description": "维护班次、排班、节假日和假期类型。可在负责范围内撤销审批补卡、取消已批准的加班、外出或出差记录。使用排班页面还需勾选“查看考勤”。"},
    {"code": "attendance:leave_proof_read", "name": "查看请假证明原件", "group": "考勤",
     "description": "查看管理范围内员工的请假证明。替员工上传还需要代录请假权限。"},
    {"code": "attendance:schedule_approval_manage", "name": "管理排班审批方案", "group": "考勤",
     "description": "核对、保存和启停排班审批方案。还需维护排班权限并负责全公司员工。"},
    {"code": "attendance:overtime_rule_manage", "name": "管理加班规则", "group": "考勤",
     "description": "维护管理范围内的加班规则。全公司范围可保存核对版本，启停计时另需考勤重算权限。"},
    {"code": "attendance:import", "name": "考勤导入", "group": "考勤",
     "description": "导入外部打卡数据。"},
    {"code": "attendance:calculate", "name": "考勤重算", "group": "考勤",
     "description": "触发考勤汇总重算。"},
    {"code": "leave:read", "name": "查看请假", "group": "考勤",
     "description": "查看负责员工的请假时段、假别和事由。请假证明原件另行授权。"},
    {"code": "leave:write", "name": "维护请假", "group": "考勤",
     "description": "代录请假，按记录状态办理批准、驳回或撤销。使用请假记录页面还需勾选“查看请假”。"},
    {"code":"payroll:attendance_period_read", "name":"查看考勤对应的工资月份", "group":"考勤",
     "description":"查看负责范围内员工的考勤起止日期和工资所属月份。"},
    {"code":"payroll:attendance_period_write", "name":"设置考勤对应的工资月份", "group":"考勤",
     "description":"为负责范围内的员工指定本期工资采用哪段考勤。"},
    {"code": "payroll:read", "name": "查看薪资", "group": "薪资",
     "description": "查看薪资方案与算薪任务。"},
    {"code": "payroll:document_register", "name": "登记历史工资原件", "group": "薪资",
     "description": "上传并保管管理范围内的历史工资原件，不代表已核定或已计入工资。"},
    {"code": "payroll:document_read", "name": "查看历史工资原件", "group": "薪资",
     "description": "按人员范围和敏感内容显示设置查看原件；尚未核对清楚的内容不能下载。"},
    {"code": "payroll:piecework_read", "name": "查看计件资料", "group": "薪资",
     "description": "查看角色范围内员工的计件数量、单价和审核记录。"},
    {"code": "payroll:piecework_price_manage", "name": "设置计件单价", "group": "薪资",
     "description": "按生效月份为公司、部门或员工设置计件单价。"},
    {"code": "payroll:piecework_write", "name": "录入计件资料", "group": "薪资",
     "description": "录入或导入计件资料并提交审核，不包含审核权限。"},
    {"code": "payroll:piecework_review", "name": "审核计件资料", "group": "薪资",
     "description": "审核他人提交的计件资料，不能审核自己提交的资料。"},
    {"code": "payroll:write", "name": "维护薪资方案", "group": "薪资",
     "description": "创建/修改/发布薪资方案。"},
    {"code": "payroll:calculate", "name": "算薪", "group": "薪资",
     "description": "执行试算。"},
    {"code": "payroll:lock", "name": "锁定工资", "group": "薪资",
     "description": "确认本期工资。重开工资需另有「办理工资重开」权限，原工资记录保留。"},
    {"code": "payroll:reopen", "name": "办理工资重开", "group": "薪资",
     "description": "按员工核对重开资格，登记或取消工资重开，保留原工资。"},
    {"code": "payroll:adjust", "name": "调整单", "group": "薪资",
     "description": "登记补发、扣回、离职余款和年度多发款。重算时逐笔确认原调整是否已计入新版。还需能查看薪资和工资金额。"},
    {"code": "payroll:issue_payslip", "name": "发放工资条", "group": "薪资",
     "description": "发放/批量发放工资条。"},
    {"code": "salary:write", "name": "维护薪资档案", "group": "薪资",
     "description": "维护员工的月薪、年薪和年度发放计划。还需能查看薪资和工资金额。"},
    {"code": "insurance:read", "name": "查看社保", "group": "社保",
     "description": "查看参保地政策与员工参保。"},
    {"code": "insurance:write", "name": "维护社保", "group": "社保",
     "description": "配置政策、建立/结束参保。"},
    {"code": "performance:read", "name": "查看绩效考核", "group": "绩效", "description": "查看负责员工的培训和总绩效得分。"},
    {"code": "performance:score", "name": "登记绩效分数", "group": "绩效", "description": "在负责范围内录入、导入和更正其他绩效成绩。"},
    {"code": "performance:configure", "name": "设置绩效考核期和权重", "group": "绩效", "description": "设置考核日期、培训占比和各项培训指标的占比。"},
    {"code": "training:read", "name": "查看培训", "group": "培训",
     "description": "查看课程、计划与题库。"},
    {"code": "training:write", "name": "管理培训", "group": "培训",
     "description": "课程/计划/题库/组卷管理。"},
    {"code": "flow:read", "name": "查看审批流", "group": "审批",
     "description": "查看流程模板与实例。"},
    {"code": "flow:write", "name": "配置审批流", "group": "审批",
     "description": "新建/修改/发布流程模板。"},
    {"code": "flow:manage_actions", "name": "管理审批办理", "group": "审批",
     "description": "在获准的人员范围内办理审批、退回、转交和加签。"},
    {"code": "system:rbac", "name": "角色权限管理", "group": "系统",
     "description": "角色/用户/权限/数据范围管理。"},
]

CATALOG_CODES = {item["code"] for item in PERMISSION_CATALOG}

VALID_DATA_SCOPES = frozenset({"self", "dept", "dept_and_children", "dept_custom", "company"})

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{2,64}$")


# ---------- 工具 ----------
def _require_rbac(principal: CurrentPrincipal) -> None:
    if not principal.has_permission("system:rbac"):
        raise Forbidden("system:rbac")


async def _lock_rbac_write(db: AsyncSession, principal: CurrentPrincipal) -> None:
    """全部账号/角色写入先排队，再锁各记录，避免角色和账号互相等待。

    同一数据库的事务锁会在提交或回滚后自动释放；等待后再核对登录，
    不能让等待期间已失效的旧登录继续保存。
    """
    await db.execute(text('SELECT pg_advisory_xact_lock(1796040601)'))
    await _check_waiting_login(db, principal)


async def _check_waiting_login(db: AsyncSession, principal: CurrentPrincipal) -> None:
    if principal.session_version is not None:
        version = await db.scalar(select(User.session_version).where(
            User.id == principal.user_id, User.status == 'active'))
        if version != principal.session_version:
            raise Unauthenticated()


async def _commit_rbac_write(
    request: Request, db: AsyncSession, principal: CurrentPrincipal, *,
    affected_user_ids=(), user_changes=None,
) -> None:
    """实际业务等待完成后核登录，再执行本次主动失效，避免误拒本人正常修改。"""
    await db.flush()
    affected = set(affected_user_ids)
    lock_ids = affected | {principal.user_id}
    if user_changes is not None:
        lock_ids.add(user_changes[0].id)
    if affected or user_changes is not None:
        # 主动失效/本人账号字段必须延后；先取得其UPDATE所需表锁，避免复核后才等维护事务。
        await db.execute(text('LOCK TABLE "app_user" IN ROW EXCLUSIVE MODE'))
    for ids, no_key in (
        (sorted(uid for uid in lock_ids if uid < principal.user_id), True),
        ([principal.user_id], False),
        (sorted(uid for uid in lock_ids if uid > principal.user_id), True),
    ):
        if ids:
            await db.execute(select(User.id).where(User.id.in_(ids)).order_by(User.id)
                             .with_for_update(key_share=no_key))
    # 先锁齐账号，再读Redis；不能先读会话后等User行锁而漏掉等待期间的退出。
    await current_login(request, db, lock=True)
    if user_changes is not None:
        user, changes = user_changes
        for field, value in changes.items():
            setattr(user, field, value)
    await bump_session_versions(db, affected)
    await db.commit()


async def _lock_rbac_read(db: AsyncSession, principal: CurrentPrincipal) -> None:
    await db.execute(text('SELECT pg_advisory_xact_lock_shared(1796040601)'))
    await _check_waiting_login(db, principal)


def _token(values: dict) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _role_token(role, codes, departments) -> str:
    return _token(dict(id=role.id, code=role.code, name=role.name, description=role.description,
        status=role.status, is_super=role.is_super, data_scope_type=role.data_scope_type,
        permission_codes=sorted(set(codes)), department_ids=sorted(set(departments)),
        field_visibility=role.field_visibility))


async def _current_role_token(db, role) -> str:
    codes = (await db.execute(text('SELECT p.code FROM permission p JOIN role_permission rp ON rp.permission_id=p.id WHERE rp.role_id=:r'), {'r':role.id})).scalars().all()
    departments = (await db.execute(select(DataScopeRule.target_department_id).where(
        DataScopeRule.role_id==role.id, DataScopeRule.scope_type=='dept_custom',
        DataScopeRule.target_department_id.isnot(None)))).scalars().all()
    return _role_token(role, codes, departments)


def _user_token(user, role_ids) -> str:
    # 不包含口令或其散列；普通登录时间变化不作配置修改。
    return _token(dict(id=user.id, username=user.username, display_name=user.display_name,
        employee_id=user.employee_id, status=user.status, must_change_password=user.must_change_password,
        session_version=user.session_version, role_ids=sorted(set(role_ids))))


def _require_token(provided, current, *, account=False):
    if not provided or provided != current:
        raise ApiError('ACCOUNT_CONFIGURATION_CHANGED' if account else 'ROLE_CONFIGURATION_CHANGED',
            '账号设置已变化或未读完整，请重新打开后核对再保存' if account else
            '角色设置已变化或未读完整，请重新读取后核对再保存', 409)


async def _assigned_roles(db, role_ids, expected):
    roles = (await db.scalars(select(Role).where(Role.id.in_(role_ids)))).all() if role_ids else []
    if len(roles) != len(set(role_ids)) or any(r.status != 'active' for r in roles):
        raise NotFound('存在无效或已停用的角色，请重新选择')
    if set(expected) != set(role_ids):
        raise ApiError('ASSIGNED_ROLES_CHANGED', '所选角色设置未读完整，请重新打开表单核对', 409)
    for role in roles:
        if expected[role.id] != await _current_role_token(db, role):
            raise ApiError('ASSIGNED_ROLES_CHANGED', '所选角色的权限已变化，请重新打开表单核对', 409)
    return roles


async def _ensure_permission_rows(db: AsyncSession, codes: set[str]) -> None:
    """把目录里的权限码补进 permission 表（幂等）。

    目录与 DB 双轨：目录管"能授予什么"，permission 表存已授予的码。
    新增权限码首次被授予时自动建行，避免手工 SQL。
    """
    rows = (await db.execute(select(Permission))).scalars().all()
    existing = {p.code for p in rows}
    for item in PERMISSION_CATALOG:
        if item["code"] in codes and item["code"] not in existing:
            db.add(Permission(
                code=item["code"], name=item["name"],
                module=item["group"], description=item["description"],
            ))
    await db.flush()


async def _grant(db: AsyncSession, role_id: int, codes: set[str]) -> None:
    await _ensure_permission_rows(db, codes)
    await db.execute(text("DELETE FROM role_permission WHERE role_id = :r"), {"r": role_id})
    for code in sorted(codes):
        pid = (await db.execute(
            select(Permission.id).where(Permission.code == code)
        )).scalar_one()
        await db.execute(
            text("INSERT INTO role_permission (role_id, permission_id) "
                 "VALUES (:r, :p) ON CONFLICT DO NOTHING"),
            {"r": role_id, "p": pid})


# ---------- 权限目录 ----------
@router.get("/rbac/permissions", response_model=list[dict])
async def list_permission_catalog(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    """权限清单（目录 + 当前 DB 存量）。角色管理页数据源。"""
    _require_rbac(principal)
    rows = (await db.execute(select(Permission).order_by(Permission.code))).scalars().all()
    existing = {p.code for p in rows}
    return [{
        "code": item["code"],
        "name": item["name"],
        "group": item["group"],
        "description": item["description"],
        "in_db": item["code"] in existing,
    } for item in PERMISSION_CATALOG]


@router.get('/rbac/field-visibility-catalog', response_model=list[dict])
async def list_field_visibility_catalog(principal: CurrentPrincipal) -> list[dict]:
    _require_rbac(principal)
    from app.services.field_visibility import FIELD_CATALOG
    return list(FIELD_CATALOG)


# ---------- 角色 ----------
@router.get("/rbac/roles", response_model=list[dict])
async def list_roles(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    """角色及各自已授权的权限码 + 数据范围 + 成员数。"""
    _require_rbac(principal)
    await _lock_rbac_read(db, principal)
    roles = (await db.execute(select(Role).order_by(Role.id))).scalars().all()
    grants: dict[int, list[str]] = {}
    rows = (await db.execute(
        text("SELECT rp.role_id, p.code FROM role_permission rp "
             "JOIN permission p ON p.id = rp.permission_id")
    )).all()
    for role_id, code in rows:
        grants.setdefault(role_id, []).append(code)
    counts: dict[int, int] = {}
    for role_id, cnt in (await db.execute(
        text("SELECT role_id, COUNT(*) FROM user_role GROUP BY role_id")
    )).all():
        counts[role_id] = cnt
    custom_departments: dict[int, list[int]] = {}
    for rule in (await db.execute(select(DataScopeRule).where(DataScopeRule.scope_type == "dept_custom"))).scalars():
        if rule.target_department_id is not None:
            custom_departments.setdefault(rule.role_id, []).append(rule.target_department_id)
    return [{
        "id": r.id, "code": r.code, "name": r.name,
        "description": r.description,
        "is_super": r.is_super, "status": r.status,
        "data_scope_type": r.data_scope_type,
        "department_ids": sorted(set(custom_departments.get(r.id, []))),
        "user_count": counts.get(r.id, 0),
        "permission_codes": sorted(grants.get(r.id, [])),
        "field_visibility": r.field_visibility,
        "configuration_token": _role_token(r, grants.get(r.id, []), custom_departments.get(r.id, [])),
    } for r in roles]


class RoleCreate(BaseModel):
    code: str = Field(min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=255)
    data_scope_type: str = Field(default="self")
    department_ids: list[int] = Field(default_factory=list, max_length=1000)
    permission_codes: list[str] = Field(default_factory=list, max_length=100)
    field_visibility: dict = Field(default_factory=dict)


class RoleUpdate(BaseModel):
    expected_configuration_token: str | None = None
    permission_codes: list[str] | None = Field(default=None, max_length=100)
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=255)
    data_scope_type: str | None = None
    department_ids: list[int] | None = Field(default=None, max_length=1000)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")
    field_visibility: dict | None = None
    expected_field_visibility: dict | None = None


@router.post("/rbac/roles", status_code=201)
async def create_role(
    payload: RoleCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """新增角色（非超管），可带初始权限集与数据范围。"""
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    if payload.data_scope_type not in VALID_DATA_SCOPES:
        raise NotFound(f"数据范围「{payload.data_scope_type}」无效，应为 {sorted(VALID_DATA_SCOPES)}")
    exists = (await db.execute(select(Role).where(Role.code == payload.code))).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"角色编码「{payload.code}」已存在")
    unknown = [c for c in payload.permission_codes if c not in CATALOG_CODES]
    if unknown:
        raise NotFound(f"未知权限码：{unknown}")

    from app.services.field_visibility import checked_policy, FieldVisibilityError
    try:
        field_visibility = checked_policy(payload.field_visibility)
    except FieldVisibilityError as exc:
        raise NotFound(str(exc)) from None

    if payload.data_scope_type == "dept_custom":
        await _validate_scope_departments(db, payload.department_ids)
    elif payload.department_ids:
        raise NotFound("请选择指定部门范围后再选择部门")

    role = Role(
        code=payload.code, name=payload.name,
        description=payload.description,
        data_scope_type=payload.data_scope_type,
        is_super=False, status="active",
        field_visibility=field_visibility,
    )
    db.add(role)
    await db.flush()
    await _grant(db, role.id, set(payload.permission_codes))
    if payload.data_scope_type == "dept_custom":
        for department_id in sorted(set(payload.department_ids)):
            db.add(DataScopeRule(role_id=role.id, scope_type="dept_custom", target_department_id=department_id))
    await _commit_rbac_write(request, db, principal)
    return {"id": role.id, "code": role.code, "name": role.name,
            "message": f"角色「{role.name}」已创建"}


@router.patch("/rbac/roles/{role_id}")
async def update_role(
    role_id: int, payload: RoleUpdate, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """改名/描述/数据范围/启停。超级管理员角色拒绝写。"""
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    role = (await db.execute(select(Role).where(Role.id == role_id).with_for_update()
                             .execution_options(populate_existing=True))).scalar_one_or_none()
    if role is None:
        raise NotFound("角色不存在")
    if role.is_super:
        raise NotFound("超级管理员角色不允许修改")
    if payload.data_scope_type is not None and payload.data_scope_type not in VALID_DATA_SCOPES:
        raise NotFound(f"数据范围「{payload.data_scope_type}」无效")
    if payload.permission_codes is not None and any(code not in CATALOG_CODES for code in payload.permission_codes):
        raise NotFound("所选功能不存在，请刷新后重新选择")
    if payload.field_visibility is not None:
        from app.services.field_visibility import checked_policy, FieldVisibilityError
        try:
            policy = checked_policy(payload.field_visibility)
        except FieldVisibilityError as exc:
            raise NotFound(str(exc)) from None
        if ('expected_field_visibility' not in payload.model_fields_set
                or payload.expected_field_visibility is None
                or payload.expected_field_visibility != role.field_visibility):
            raise ApiError('ROLE_DISPLAY_CHANGED', '显示设置已变化或未读完整，请重新打开后核对再保存', 409)
    _require_token(payload.expected_configuration_token, await _current_role_token(db, role))
    if payload.field_visibility is not None:
        role.field_visibility = policy
    chosen_scope = payload.data_scope_type or role.data_scope_type
    if chosen_scope == "dept_custom":
        chosen_ids = payload.department_ids
        if chosen_ids is None:
            chosen_ids = list((await db.execute(select(DataScopeRule.target_department_id).where(DataScopeRule.role_id == role.id, DataScopeRule.scope_type == "dept_custom"))).scalars())
        await _validate_scope_departments(db, chosen_ids)
    elif payload.department_ids:
        raise NotFound("请选择指定部门范围后再选择部门")
    if payload.department_ids is not None and chosen_scope == "dept_custom":
        await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id == role.id, DataScopeRule.scope_type == "dept_custom"))
        for department_id in sorted(set(payload.department_ids)):
            db.add(DataScopeRule(role_id=role.id, scope_type="dept_custom", target_department_id=department_id))

    if payload.permission_codes is not None:
        await _grant(db, role.id, set(payload.permission_codes))
    if payload.name is not None:
        role.name = payload.name
    if payload.description is not None:
        role.description = payload.description
    if payload.data_scope_type is not None:
        role.data_scope_type = payload.data_scope_type
    if payload.status is not None:
        role.status = payload.status

    # 数据范围/停用影响会话内的判定 → 强制该角色用户重登
    affected = (await db.execute(
        select(UserRole.user_id).where(UserRole.role_id == role_id)
    )).scalars().all()
    await _commit_rbac_write(request, db, principal, affected_user_ids=affected)
    if affected:
        await invalidate_sessions_for_users(get_redis(), affected)
    return {"id": role.id, "message": f"角色「{role.name}」已更新，相关用户重新登录后生效"}


class GrantIn(BaseModel):
    permission_codes: list[str] = Field(min_length=0, max_length=100)
    expected_configuration_token: str | None = None


@router.post("/rbac/roles/{role_id}/permissions", response_model=dict)
async def grant_role_permissions(
    role_id: int, payload: GrantIn, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """覆盖式设置角色权限（全量替换传入的权限码集合）。

    幂等：同一集合重复提交结果一致。
    目录外权限码拒绝——防手滑写错码导致角色静默失权。
    """
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    role = (await db.execute(select(Role).where(Role.id == role_id).with_for_update()
                             .execution_options(populate_existing=True))).scalar_one_or_none()
    if role is None:
        raise NotFound("角色不存在")
    if role.is_super:
        raise NotFound(
            "超级管理员角色拥有一切权限，不需要也不应该配置权限码。"
        )

    unknown = [c for c in payload.permission_codes if c not in CATALOG_CODES]
    if unknown:
        raise NotFound(f"未知权限码：{unknown}。可用清单见 GET /rbac/permissions")

    _require_token(payload.expected_configuration_token, await _current_role_token(db, role))
    await _grant(db, role_id, set(payload.permission_codes))

    # 服务端权威：会话里缓存了 permission_codes，授权变更必须即时生效。
    # 使该角色全部用户的现有会话失效，强制重新登录装载新权限。
    affected = (
        await db.execute(select(UserRole.user_id).where(UserRole.role_id == role_id))
    ).scalars().all()
    await _commit_rbac_write(request, db, principal, affected_user_ids=affected)
    invalidated = await invalidate_sessions_for_users(get_redis(), affected)

    return {
        "role_id": role_id,
        "permission_codes": sorted(payload.permission_codes),
        "message": (
            f"角色「{role.name}」权限已更新为 {len(payload.permission_codes)} 项。"
            + (f"已强制下线 {invalidated} 个在线会话，重新登录后生效。" if invalidated else "相关用户重新登录后生效。")
        ),
    }


# ---------- 用户管理 ----------
@router.get("/rbac/users")
async def list_users(
    db: DbSession,
    principal: CurrentPrincipal,
    keyword: str | None = Query(default=None, max_length=64),
    has_employee: str | None = Query(default=None, pattern="^(yes|no)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    user_id: int | None = Query(default=None, ge=1),
) -> dict:
    """账号列表：用户名/显示名/关联员工/角色/状态。"""
    _require_rbac(principal)
    await _lock_rbac_read(db, principal)
    stmt = select(User)
    count_stmt = select(func.count(User.id))
    conds = []
    if user_id is not None:
        conds.append(User.id == user_id)
    if keyword:
        like = f"%{keyword}%"
        conds.append(User.username.ilike(like))
    if has_employee == "yes":
        conds.append(User.employee_id.isnot(None))
    elif has_employee == "no":
        conds.append(User.employee_id.is_(None))
    if conds:
        stmt = stmt.where(*conds)
        count_stmt = count_stmt.where(*conds)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (
        await db.execute(
            stmt.order_by(User.id)
            .offset((page - 1) * page_size).limit(page_size)
        )
    ).scalars().all()

    emp_ids = {u.employee_id for u in rows if u.employee_id}
    emp_map: dict[int, Employee] = {}
    if emp_ids:
        for e in (await db.execute(select(Employee).where(Employee.id.in_(emp_ids)))).scalars().all():
            emp_map[e.id] = e
    user_ids = [u.id for u in rows]
    role_map: dict[int, list[dict]] = {}
    if user_ids:
        for uid, rid, rname, rcode, is_super in (await db.execute(
            text("SELECT ur.user_id, r.id, r.name, r.code, r.is_super "
                 "FROM user_role ur JOIN role r ON r.id = ur.role_id "
                 "WHERE ur.user_id = ANY(:ids)"),
            {"ids": user_ids},
        )).all():
            role_map.setdefault(uid, []).append(
                {"id": rid, "name": rname, "code": rcode, "is_super": is_super}
            )
    return {
        "total": total,
        "items": [{
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name,
            "employee_id": u.employee_id,
            "employee_no": emp_map[u.employee_id].employee_no if u.employee_id in emp_map else None,
            "employee_name": emp_map[u.employee_id].name if u.employee_id in emp_map else None,
            "status": u.status,
            "must_change_password": u.must_change_password,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "roles": role_map.get(u.id, []),
            "configuration_token": _user_token(u, [r['id'] for r in role_map.get(u.id, [])]),
        } for u in rows],
    }


class PasswordPolicyUpdate(BaseModel):
    enabled: bool = Field(strict=True)
    min_length: int = Field(strict=True, ge=8, le=64)
    min_types: int = Field(strict=True, ge=1, le=4)
    expected_version: int = Field(strict=True, ge=0)


@router.get('/rbac/password-policy')
async def admin_password_policy(db: DbSession, principal: CurrentPrincipal):
    _require_rbac(principal)
    return await read_policy(db)


@router.put('/rbac/password-policy')
async def save_password_policy(payload: PasswordPolicyUpdate, request: Request, db: DbSession, principal: CurrentPrincipal):
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    await lock_policy(db, writing=True)
    current = await read_policy(db)
    if current['version'] != payload.expected_version:
        raise ApiError('PASSWORD_RULE_CHANGED', '另一位管理员已更新密码要求，请重新读取后再保存。', 409)
    row = await db.get(PasswordPolicy, 1)
    if row is None:
        row = PasswordPolicy(id=1)
        db.add(row)
    row.enabled, row.min_length, row.min_types = payload.enabled, payload.min_length, payload.min_types
    row.version = current['version'] + 1
    result = dict(enabled=row.enabled, min_length=row.min_length, min_types=row.min_types, version=row.version)
    await _commit_rbac_write(request, db, principal)
    return result


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=64)
    display_name: str | None = Field(default=None, max_length=64)
    employee_id: int | None = None
    role_ids: list[int] = Field(default_factory=list, max_length=20)
    expected_role_tokens: dict[int, str] = Field(default_factory=dict, max_length=20)


class UserUpdate(BaseModel):
    expected_configuration_token: str | None = None
    expected_role_tokens: dict[int, str] = Field(default_factory=dict, max_length=20)
    display_name: str | None = Field(default=None, max_length=64)
    employee_id: int | None = None
    clear_employee: bool = False
    role_ids: list[int] | None = Field(default=None, max_length=20)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")
    reset_password: str | None = Field(default=None, min_length=6, max_length=64)


@router.post("/rbac/users", status_code=201)
async def create_user(
    payload: UserCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """建号：初始密码由管理员给，首登强制改密。"""
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    await lock_policy(db)
    await check_password(db, payload.password)
    if not USERNAME_RE.match(payload.username):
        raise NotFound("用户名只允许字母/数字/_ . @ -，长度 2-64")
    exists = (await db.execute(
        select(User).where(User.username == payload.username)
    )).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"用户名「{payload.username}」已存在")
    emp = None
    if payload.employee_id is not None:
        emp = await db.get(Employee, payload.employee_id)
        if emp is None:
            raise NotFound("关联的员工不存在")
    roles = await _assigned_roles(db, payload.role_ids, payload.expected_role_tokens)

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name
        or (emp.name if emp is not None else None),
        employee_id=payload.employee_id,
        must_change_password=True,
        status="active",
    )
    db.add(user)
    await db.flush()
    for r in roles:
        db.add(UserRole(user_id=user.id, role_id=r.id))
    await _commit_rbac_write(request, db, principal)
    return {"id": user.id, "username": user.username,
            "message": f"账号「{user.username}」已创建，首次登录需修改密码"}


@router.patch("/rbac/users/{user_id}")
async def update_user(
    user_id: int, payload: UserUpdate, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """改显示名/关联员工/分配角色/重置密码/启停。"""
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    if payload.reset_password is not None:
        await lock_policy(db)
        await check_password(db, payload.reset_password)
    user = (await db.execute(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if user is None:
        raise NotFound("账号不存在")
    role_ids = (await db.scalars(select(UserRole.role_id).where(UserRole.user_id == user.id))).all()
    _require_token(payload.expected_configuration_token, _user_token(user, role_ids), account=True)
    chosen_roles = await _assigned_roles(db, payload.role_ids, payload.expected_role_tokens) if payload.role_ids is not None else []

    # 先保存待改值，不提前改变本人状态/密码/登录版本；末端复核仍核对原有效登录。
    changes = {}
    if payload.reset_password is not None:
        changes.update(password_hash=hash_password(payload.reset_password), must_change_password=True,
                       failed_attempts=0, locked_until=None)

    if payload.display_name is not None:
        changes['display_name'] = payload.display_name

    if payload.clear_employee:
        changes['employee_id'] = None
    elif payload.employee_id is not None:
        emp = (await db.scalars(select(Employee).where(Employee.id == payload.employee_id)
                               .with_for_update(read=True, key_share=True))).one_or_none()
        if emp is None:
            raise NotFound("关联的员工不存在")
        changes['employee_id'] = payload.employee_id

    if payload.status is not None:
        changes['status'] = payload.status

    invalidate = False
    if payload.role_ids is not None:
        await db.execute(
            text("DELETE FROM user_role WHERE user_id = :u"), {"u": user_id})
        for r in chosen_roles:
            db.add(UserRole(user_id=user_id, role_id=r.id))
        invalidate = True

    revoke = payload.reset_password is not None or payload.status is not None or invalidate or payload.clear_employee or payload.employee_id is not None
    await _commit_rbac_write(request, db, principal,
        affected_user_ids=[user_id] if revoke else [], user_changes=(user, changes))
    if revoke:
        await invalidate_sessions_for_users(get_redis(), [user_id])
    return {"id": user.id, "message": f"账号「{user.username}」已更新"}


class MatchAccountsRequest(BaseModel):
    role_ids: list[int] = Field(default_factory=list, max_length=20)
    expected_role_tokens: dict[int, str] = Field(default_factory=dict, max_length=20)
    """批量建号参数。"""

    password: str = Field(min_length=6, max_length=64,
                          description="统一初始密码，首登强制改密")


@router.post("/rbac/users/match-employees")
async def match_employee_accounts(
    payload: MatchAccountsRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """为还没有账号的在职员工批量生成登录账号（用户名=工号）。

    P5 落地：花名册里的每个员工都应该能登录。
    - 用户名 = 工号（employee_no，唯一）
    - display_name = 姓名
    - 首登强制改密
    已有账号的员工跳过；重复执行幂等。
    """
    _require_rbac(principal)
    await _lock_rbac_write(db, principal)
    await lock_policy(db)
    await check_password(db, payload.password)
    roles = await _assigned_roles(db, payload.role_ids, payload.expected_role_tokens)
    emps = (await db.execute(
        select(Employee).where(Employee.status != "left").order_by(Employee.id)
    )).scalars().all()
    if not emps:
        await _commit_rbac_write(request, db, principal)
        return {"created": 0, "skipped": 0, "items": [], "message": "没有在职员工"}

    existing_usernames = set((await db.execute(select(User.username))).scalars().all())
    linked = set((await db.execute(
        select(User.employee_id).where(User.employee_id.isnot(None))
    )).scalars().all())

    created, skipped, items = 0, 0, []
    pw_hash = hash_password(payload.password)
    for e in emps:
        if e.id in linked or e.employee_no in existing_usernames:
            skipped += 1
            continue
        user = User(
            username=e.employee_no,
            password_hash=pw_hash,
            display_name=e.name,
            employee_id=e.id,
            must_change_password=True,
            status="active",
        )
        db.add(user)
        await db.flush()
        for role in roles:
            db.add(UserRole(user_id=user.id, role_id=role.id))
        existing_usernames.add(e.employee_no)
        linked.add(e.id)
        created += 1
        items.append({"username": e.employee_no, "name": e.name})
    await _commit_rbac_write(request, db, principal)
    msg = f"已为 {created} 名员工创建账号（用户名=工号，首登强制改密）"
    if skipped:
        msg += f"，跳过 {skipped} 名（已有账号或已关联）"
    return {"created": created, "skipped": skipped, "items": items, "message": msg}


# ---------- 数据权限（角色 data_scope_type 选项） ----------
@router.get("/rbac/data-scopes")
async def list_data_scopes(principal: CurrentPrincipal) -> list[dict]:
    """数据范围选项（角色编辑用）。"""
    _require_rbac(principal)
    return [
        {"value": "company", "label": "全公司"},
        {"value": "dept_and_children", "label": "本部门及下级"},
        {"value": "dept", "label": "仅本部门"},
        {"value": "dept_custom", "label": "指定部门"},
        {"value": "self", "label": "仅本人数据"},
    ]


async def _validate_scope_departments(db, ids):
    requested = set(ids)
    if not requested or any(not isinstance(i, int) or i <= 0 for i in requested):
        raise NotFound("请至少选择一个有效部门")
    found = set((await db.execute(select(Department.id).where(Department.id.in_(requested)))).scalars())
    if found != requested:
        raise NotFound("所选部门不存在，请刷新后重新选择")


@router.get("/rbac/employees")
async def account_employee_options(db: DbSession, principal: CurrentPrincipal,
                                   page: int = Query(default=1, ge=1),
                                   page_size: int = Query(default=200, ge=1, le=200)) -> dict:
    _require_rbac(principal)
    total = (await db.execute(select(func.count(Employee.id)))).scalar_one()
    employees = (await db.execute(select(Employee).order_by(Employee.id).offset((page-1)*page_size).limit(page_size))).scalars().all()
    return {"total": total, "items": [{"id": e.id, "employee_no": e.employee_no, "name": e.name} for e in employees]}


@router.get("/rbac/departments")
async def role_department_options(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_rbac(principal)
    departments = (await db.execute(select(Department).order_by(Department.id))).scalars().all()
    return [{"id": d.id, "name": d.name} for d in departments]
