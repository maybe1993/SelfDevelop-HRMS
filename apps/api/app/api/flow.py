"""W10 审批流可视化配置 API（P6）。

此前状态：FlowTemplate/FlowTemplateVersion 模型和校验服务都在，
但没有任何管理端点——审批流只能靠数据库手工插入，前端无处配置。

本模块补齐：
- GET/POST /flow/templates            模板列表/新建
- GET/PUT  /flow/templates/{id}       模板详情/更新草稿定义
- POST     /flow/templates/{id}/validate   静态校验（收集全部错误）
- POST     /flow/templates/{id}/publish    发布（冻结版本，当前版本指针切换）
- GET      /flow/instances                 实例列表（管理端观测）
- DELETE   /flow/templates/{id}            删除（仅草稿）

权限：flow:read / flow:write。
安全：发布走 approval_template.validate_definition 全量校验，
任一错误拒绝发布——配置错误的模板一旦上线会导致申请卡死。
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.services.approval_step_fields import field_settings_errors, step_field_catalog
from app.services.employee_access import employee_access
from app.core.login_access import current_login
from app.services.approval_visibility import approval_row_view, require_approval_contents
from app.api.auth import ApiError
from app.services.request_contract import condition_fields
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.approval import (
    BUSINESS_TYPES,
    FlowActionLog,
    FlowInstance,
    FlowNodeDef,
    FlowNodeInstance,
    FlowTemplate,
    FlowTemplateVersion,
)
from app.services.approval_template import (
    BUSINESS_TYPE_LABELS,
    TemplateValidationError,
    validate_business_type,
    validate_definition,
)

router = APIRouter(prefix="/api/v1/flow", tags=["flow"])


async def _check_flow_write(request: Request, db) -> None:
    # 节点、版本引用及额度释放的实际等待全部结束后，再复核本次登录。
    await db.flush()
    await current_login(request, db, lock=True)


def _require_flow_read(principal: CurrentPrincipal) -> None:
    if not principal.has_permission("flow:read"):
        raise Forbidden("flow:read")


def _require_flow_write(principal: CurrentPrincipal) -> None:
    if not principal.has_permission("flow:write"):
        raise Forbidden("flow:write")


class TemplateCreate(BaseModel):
    business_type: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    definition: dict = Field(default_factory=lambda: {"nodes": [], "config": {"routing_version": 2}})


def draft_token(template, version):
    data = [template.id, template.name, template.status, template.current_version_id,
            version.id if version else None, version.published if version else False,
            version.definition if version else None]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def check_draft(expected, template, version):
    if expected is not None and expected != draft_token(template, version):
        raise ApiError("FLOW_DRAFT_CHANGED", "流程已被其他人修改，请重新打开核对后再操作。", 409)


class TemplateUpdate(BaseModel):
    expected_draft_token: str | None = Field(default=None, min_length=64, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=128)
    definition: dict | None = None


@router.get("/business-types")
async def list_business_types(principal: CurrentPrincipal) -> list[dict]:
    """业务类型清单（新建模板下拉）。"""
    _require_flow_read(principal)
    return [
        {"value": bt, "label": BUSINESS_TYPE_LABELS.get(bt, bt), "fields": step_field_catalog(bt)}
        for bt in BUSINESS_TYPES
    ]


@router.get("/templates")
async def list_templates(
    db: DbSession, principal: CurrentPrincipal,
) -> list[dict]:
    _require_flow_read(principal)
    rows = (await db.execute(
        select(FlowTemplate).order_by(FlowTemplate.business_type)
    )).scalars().all()
    ver_ids = {t.current_version_id for t in rows if t.current_version_id}
    ver_map: dict[int, FlowTemplateVersion] = {}
    if ver_ids:
        for v in (await db.execute(
            select(FlowTemplateVersion).where(FlowTemplateVersion.id.in_(ver_ids))
        )).scalars().all():
            ver_map[v.id] = v
    return [{
        "id": t.id,
        "business_type": t.business_type,
        "business_type_label": BUSINESS_TYPE_LABELS.get(t.business_type, t.business_type),
        "name": t.name,
        "status": t.status,
        "current_version_id": t.current_version_id,
        "current_version": ver_map[t.current_version_id].version if t.current_version_id in ver_map else None,
        "node_count": len((ver_map[t.current_version_id].definition or {}).get("nodes", []))
        if t.current_version_id in ver_map else 0,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    } for t in rows]


@router.post("/templates", status_code=201)
async def create_template(
    payload: TemplateCreate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """新建模板（draft）。同名业务类型已有模板时允许并存草稿，
    但发布后该业务类型以最新发布版本为准（发起申请取 published 的模板）。"""
    _require_flow_write(principal)
    try:
        validate_business_type(payload.business_type)
    except TemplateValidationError as e:
        raise NotFound(str(e))
    errors = validate_definition(payload.definition) + field_settings_errors(payload.business_type, payload.definition)
    if errors and (payload.definition.get("nodes") or []):
        # 空定义允许存草稿；有节点但非法则拒绝——避免藏坏数据
        raise NotFound("流程设置还需修改。" + "；".join(errors))

    exists = (await db.execute(
        select(FlowTemplate).where(FlowTemplate.business_type == payload.business_type)
    )).scalar_one_or_none()
    if exists is not None:
        raise NotFound(
            f"「{BUSINESS_TYPE_LABELS.get(payload.business_type, '此类申请')}」已有模板「{exists.name}」"
            f"（每个业务类型只允许一条流程）。如需调整请在原模板上设计新版并发布。"
        )

    tpl = FlowTemplate(
        business_type=payload.business_type, name=payload.name, status="draft",
    )
    db.add(tpl)
    await db.flush()

    ver = FlowTemplateVersion(
        template_id=tpl.id, version=1,
        definition=payload.definition, variables=[],
        published=False,
    )
    db.add(ver)
    await db.flush()
    await _sync_node_defs(db, ver.id, payload.definition)
    tpl.current_version_id = ver.id
    await _check_flow_write(request, db)
    await db.commit()
    return {"id": tpl.id, "version_id": ver.id, "message": "模板已创建（草稿）"}


async def _sync_node_defs(db: DbSession, version_id: int, definition: dict) -> None:
    """把 JSON 定义展开到 flow_node_def（按节点查询/统计用）。"""
    from sqlalchemy import delete

    await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id == version_id))
    for idx, node in enumerate(definition.get("nodes") or []):
        if not isinstance(node, dict) or not node.get("id"):
            continue
        db.add(FlowNodeDef(
            version_id=version_id,
            node_key=str(node["id"]),
            node_type=node.get("type", "approval"),
            name=node.get("name", node["id"]),
            sort_no=idx,
            config={k: v for k, v in node.items() if k not in ("id", "type", "name")},
        ))


@router.get("/templates/{template_id}")
async def get_template(
    template_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_flow_read(principal)
    tpl = await db.get(FlowTemplate, template_id)
    if tpl is None:
        raise NotFound("模板不存在")
    vers = (await db.execute(
        select(FlowTemplateVersion)
        .where(FlowTemplateVersion.template_id == template_id)
        .order_by(FlowTemplateVersion.version.desc())
    )).scalars().all()
    latest = vers[0] if vers else None
    return {
        "id": tpl.id,
        "business_type": tpl.business_type,
        "business_type_label": BUSINESS_TYPE_LABELS.get(tpl.business_type, tpl.business_type),
        "name": tpl.name,
        "status": tpl.status,
        "current_version_id": tpl.current_version_id,
        "definition": latest.definition if latest else {"nodes": []},
        "draft_token": draft_token(tpl, latest),
        "condition_fields": condition_fields(tpl.business_type),
        "fields": step_field_catalog(tpl.business_type),
        "versions": [{
            "id": v.id, "version": v.version, "published": v.published,
            "published_at": v.published_at.isoformat() if v.published_at else None,
            "node_count": len((v.definition or {}).get("nodes", [])),
        } for v in vers],
    }


@router.put("/templates/{template_id}")
async def update_template(
    template_id: int, payload: TemplateUpdate, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """更新草稿定义/改名。已发布模板修改会生成新草稿版本（发布时冻结）。"""
    _require_flow_write(principal)
    tpl = await db.scalar(select(FlowTemplate).where(FlowTemplate.id == template_id)
        .with_for_update().execution_options(populate_existing=True))
    if tpl is None:
        raise NotFound("模板不存在")

    latest = (await db.execute(
        select(FlowTemplateVersion)
        .where(FlowTemplateVersion.template_id == template_id)
        .order_by(FlowTemplateVersion.version.desc())
    )).scalars().first()

    check_draft(payload.expected_draft_token, tpl, latest)
    if payload.name is not None:
        tpl.name = payload.name

    if payload.definition is not None:
        from app.services.approval_canvas_layout import is_canvas_definition
        if is_canvas_definition(payload.definition) and payload.definition.get('nodes') != []:
            errors = validate_definition(payload.definition) + field_settings_errors(tpl.business_type, payload.definition)
            if errors:
                raise NotFound("流程设置还需修改。" + "；".join(errors))
        if latest is None or latest.published:
            draft = FlowTemplateVersion(
                template_id=template_id, version=latest.version + 1 if latest else 1,
                definition=payload.definition, variables=latest.variables if latest else [], published=False,
            )
            db.add(draft)
            await db.flush()
        else:
            draft = latest
            draft.definition = payload.definition
        if tpl.status == "published":
            published = await db.scalar(select(FlowTemplateVersion.id).where(
                FlowTemplateVersion.template_id == template_id, FlowTemplateVersion.published.is_(True)
            ).order_by(FlowTemplateVersion.version.desc()).limit(1))
            if published is not None:
                tpl.current_version_id = published
        else:
            tpl.current_version_id = draft.id
        await _sync_node_defs(db, draft.id, payload.definition)

    await _check_flow_write(request, db)
    await db.commit()
    return {"id": tpl.id, "message": "模板已保存"}


async def _publication_errors(db, kind, definition, *, freeze=False):
    from app.models.system import User
    from app.services.approval_template import named_approvers

    errors = validate_definition(definition) + field_settings_errors(kind, definition)
    if errors:
        return errors
    selected = named_approvers(definition)
    if not selected:
        return []
    user_ids = set().union(*selected.values())
    query = select(User.id).where(User.id.in_(user_ids), User.status == "active").order_by(User.id)
    if freeze:
        query = query.with_for_update(read=True)
    active = set((await db.scalars(query)).all())
    return [f"第 {step} 个步骤中有审批人账号已停用或不存在，请重新选择。"
            for step, ids in selected.items() if ids - active]


@router.post("/templates/{template_id}/validate")
async def validate_template(
    template_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """静态校验：收集全部错误（HR 一次看到所有问题）。"""
    _require_flow_write(principal)
    tpl = await db.get(FlowTemplate, template_id)
    if tpl is None:
        raise NotFound("模板不存在")
    ver = (await db.execute(
        select(FlowTemplateVersion)
        .where(FlowTemplateVersion.template_id == template_id)
        .order_by(FlowTemplateVersion.version.desc())
    )).scalars().first()
    if ver is None:
        return {"ok": False, "errors": ["模板还没有任何版本"]}
    errors = await _publication_errors(db, tpl.business_type, ver.definition)
    return {"ok": not errors, "errors": errors, "draft_token": draft_token(tpl, ver)}


class PublishRequest(BaseModel):
    expected_draft_token: str | None = Field(default=None, min_length=64, max_length=64)
    comment: str | None = Field(default=None, max_length=255)


@router.post("/templates/{template_id}/publish")
async def publish_template(
    template_id: int, payload: PublishRequest, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """发布：校验 → 冻结当前版本 → 模板 status=published、指针指向该版本。"""
    _require_flow_write(principal)
    tpl = await db.scalar(select(FlowTemplate).where(FlowTemplate.id == template_id)
        .with_for_update().execution_options(populate_existing=True))
    if tpl is None:
        raise NotFound("模板不存在")
    ver = (await db.execute(
        select(FlowTemplateVersion)
        .where(FlowTemplateVersion.template_id == template_id)
        .order_by(FlowTemplateVersion.version.desc())
    )).scalars().first()
    if ver is None:
        raise NotFound("模板还没有版本，无法发布")

    check_draft(payload.expected_draft_token, tpl, ver)
    # 同一业务类型下其他已发布模板停用（一个业务类型一条生效流程）
    others = (await db.execute(
        select(FlowTemplate).where(
            FlowTemplate.business_type == tpl.business_type,
            FlowTemplate.id != template_id,
            FlowTemplate.status == "published",
        )
    )).scalars().all()
    for o in others:
        o.status = "disabled"

    ver.published = True
    ver.published_by = principal.user_id
    ver.published_at = datetime.now(timezone.utc)
    tpl.status = "published"
    tpl.current_version_id = ver.id
    # 先等模板和版本写入就绪，再锁定指定审批人的账号，避免等待模板时阻住账号维护。
    # 以下核对和实际发布在同一事务中；核对未通过，模板和旧版本的状态一起回滚。
    await db.flush()
    errors = await _publication_errors(db, tpl.business_type, ver.definition, freeze=True)
    if errors:
        raise NotFound("流程尚未发布。" + "；".join(errors))
    await _check_flow_write(request, db)
    await db.commit()
    return {
        "id": tpl.id, "version": ver.version,
        "message": f"「{tpl.name}」v{ver.version} 已发布"
        + (f"，同类型的 {len(others)} 个旧模板已停用" if others else ""),
    }


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """删除模板：仅草稿可删；发布过的模板停用而不删（历史实例可追溯）。"""
    _require_flow_write(principal)
    tpl = await db.scalar(select(FlowTemplate).where(FlowTemplate.id == template_id)
        .with_for_update().execution_options(populate_existing=True))
    if tpl is None:
        raise NotFound("模板不存在")
    if tpl.status == "published":
        raise NotFound("已发布的模板不能删除，只能停用或发布新版")

    # 先锁模板，再按固定顺序锁其版本；历史引用检查期间不能再插入新的版本/实例引用。
    versions = (await db.scalars(select(FlowTemplateVersion)
        .where(FlowTemplateVersion.template_id == template_id).order_by(FlowTemplateVersion.id)
        .with_for_update().execution_options(populate_existing=True))).all()
    version_ids = [version.id for version in versions]
    running = (await db.execute(
        select(func.count(FlowInstance.id)).where(
            FlowInstance.template_version_id.in_(version_ids),
            FlowInstance.status == "pending",
        )
    )).scalar_one()
    if running:
        raise NotFound(f"该模板还有 {running} 个进行中的审批实例，不能删除")

    referenced = await db.scalar(select(func.count(FlowInstance.id)).where(
        FlowInstance.template_version_id.in_(version_ids)))
    if referenced:
        raise NotFound("该模板已有审批记录，需保留原流程和版本，不能删除")
    if any(version.published or version.published_at is not None for version in versions):
        raise NotFound("该模板曾发布过，需保留原流程和版本，不能删除")
    other_reference = await db.scalar(select(func.count(FlowTemplate.id)).where(
        FlowTemplate.id != template_id, FlowTemplate.current_version_id.in_(version_ids)))
    if other_reference:
        raise NotFound("该模板的版本还被其他流程引用，请先由HR核对，不能删除")

    # 实际迁移中的版本→模板外键不级联：先解开当前指针，再删节点、版本，最后删草稿。
    tpl.current_version_id = None
    await db.flush()
    await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(version_ids)))
    await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id.in_(version_ids)))
    await db.delete(tpl)
    await _check_flow_write(request, db)
    await db.commit()
    return {"message": f"模板「{tpl.name}」已删除"}


@router.get("/instances")
async def list_instances(
    db: DbSession, principal: CurrentPrincipal,
    status: str | None = Query(default=None, pattern="^(pending|approved|rejected|withdrawn|terminated)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """审批实例列表（管理端观测）。"""
    _require_flow_read(principal)
    access = await employee_access(db, principal)
    predicate = _instance_scope(access)
    stmt = select(FlowInstance).where(predicate)
    count_stmt = select(func.count(FlowInstance.id)).where(predicate)
    if status:
        stmt = stmt.where(FlowInstance.status == status)
        count_stmt = count_stmt.where(FlowInstance.status == status)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (await db.execute(
        stmt.order_by(FlowInstance.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    # 当前待办审批人（运营观测：这单在谁手上）
    pending_rows = (await db.execute(
        select(FlowNodeInstance.instance_id, FlowNodeInstance.node_key,
               FlowNodeInstance.name, FlowNodeInstance.assignee_id)
        .where(
            FlowNodeInstance.instance_id.in_([i.id for i in rows] or [0]),
            FlowNodeInstance.status == "pending",
        )
    )).all()
    from app.models.system import User as _User

    assignee_ids = {r[3] for r in pending_rows}
    user_names: dict[int, str] = {}
    if assignee_ids:
        for u in (await db.execute(
            select(_User.id, _User.display_name, _User.username)
            .where(_User.id.in_(assignee_ids))
        )).all():
            user_names[u[0]] = u[1] or u[2]
    pending_map: dict[int, list[dict]] = {}
    for iid, nkey, nname, aid in pending_rows:
        pending_map.setdefault(iid, []).append({
            "node_key": nkey, "name": nname,
            "assignee_id": aid, "assignee_name": user_names.get(aid, f"#{aid}") if aid is not None else "等待管理员处理",
        })
    return {
        "total": total,
        "items": [approval_row_view({
            "id": i.id, "business_type": i.business_type,
            "business_type_label": BUSINESS_TYPE_LABELS.get(i.business_type, i.business_type),
            "status": i.status,
            "title": None,
            "applicant_name": None,
            "form": i.form_snapshot,
            "current_node_key": i.current_node_key,
            "pending_nodes": pending_map.get(i.id, []),
            "submitted_at": i.created_at.isoformat() if i.created_at else None,
            "finished_at": i.finished_at.isoformat() if i.finished_at else None,
        }, principal) for i in rows],
    }


class TerminateBody(BaseModel):
    reason: str = Field(min_length=1, max_length=255)


@router.post("/instances/{instance_id}/terminate")
async def terminate_instance(
    instance_id: int, payload: TerminateBody, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """管理员终止进行中的审批实例（对标明道云「中止流程」运维语义）。"""
    _require_flow_write(principal)
    access = await employee_access(db, principal)
    inst = (await db.execute(select(FlowInstance).where(FlowInstance.id == instance_id, _instance_scope(access)).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if inst is None:
        raise NotFound("审批实例不存在或无权访问")
    if inst.business_type == 'si_change':
        raise NotFound('旧参保申请只供查看。如需变更，请由 HR 在社保福利中办理。')
    if inst.status != "pending":
        raise NotFound("该实例已结束，无需终止")
    require_approval_contents(principal, inst.business_type, inst.form_snapshot, instance_id=inst.id)
    now = datetime.now(timezone.utc)
    inst.status = "terminated"
    inst.finished_at = now
    from app.api.leave_actions import apply_leave_usage
    await apply_leave_usage(db, "release_instance", inst)
    if inst.business_type == 'training':
        from app.services.training_reservations import release
        await release(db, inst)
    pend = (await db.execute(
        select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == inst.id,
            FlowNodeInstance.status == "pending",
        )
    )).scalars().all()
    for n in pend:
        n.status = "cancelled"
    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=None, node_key=None,
        action="terminate", actor_id=principal.user_id,
        comment=payload.reason, form_snapshot={},
        created_at=now,
    ))
    await _check_flow_write(request, db)
    access = await employee_access(db, principal)
    inst = (await db.execute(select(FlowInstance).where(FlowInstance.id == instance_id, _instance_scope(access))
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if inst is None:
        raise NotFound("审批实例不存在或无权访问")
    require_approval_contents(principal, inst.business_type, inst.form_snapshot, instance_id=inst.id)
    await db.commit()
    return {"instance_id": inst.id, "status": inst.status,
            "message": "审批实例已终止。"}


def _instance_scope(access):
    from sqlalchemy import String, cast, true
    from app.models.system import Employee
    if access.unrestricted:
        return true()
    # 只信创建申请时由服务器写入的员工快照；历史缺失身份时不猜测。
    from app.models.schedule_change import ScheduleChangeRequest
    from app.services.secondment import attendance_date_scope
    from sqlalchemy import and_, or_
    own_employee = FlowInstance.form_snapshot['applicant_employee_id'].as_string().in_(
        select(cast(Employee.id, String)).where(access.predicate()))
    affected_employee = FlowInstance.id.in_(select(ScheduleChangeRequest.instance_id)
        .where(attendance_date_scope(access, ScheduleChangeRequest.employee_id, ScheduleChangeRequest.work_date)))
    return or_(and_(FlowInstance.business_type == 'schedule_change', affected_employee),
               and_(FlowInstance.business_type != 'schedule_change', own_employee))


@router.get("/designer-options")
async def designer_options(db: DbSession, principal: CurrentPrincipal) -> dict:
    """流程配置所需的选项，不返回账号权限、登录记录或人事档案。"""
    _require_flow_write(principal)
    from app.models.system import User, Role
    from app.models.hr import Position
    users = (await db.execute(select(User).where(User.status == "active").order_by(User.id))).scalars().all()
    roles = (await db.execute(select(Role).where(Role.status == "active", Role.is_super.is_(False)).order_by(Role.id))).scalars().all()
    positions = (await db.execute(select(Position).order_by(Position.id))).scalars().all()
    return {"users": [{"id": u.id, "username": u.username, "display_name": u.display_name} for u in users],
            "roles": [{"id": r.id, "name": r.name} for r in roles],
            "positions": [{"id": p.id, "name": p.name} for p in positions]}
