"""W7 培训管理 API：课程、计划、报名、题库、组卷。

权限：training:read / training:write。
组卷是发布试卷前的"试组"——同参数可重复生成（seed 复现），
生成的试卷落库存快照，之后题库变更不影响已生成试卷。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.system import Employee
from app.services import training_reservations as seats
from app.services.employee_access import employee_access
from app.core.login_access import current_login
from app.services.attendance_freshness import lock_employees
from app.models.training import (
    ExamPaper,
    ExamQuestion,
    PlanExamPaper,
    TrainingCourse,
    TrainingEnrollment,
    TrainingReservation,
    TrainingExamAttempt,
    TrainingExamRetry,
    TrainingPlan,
    TrainingPlanCourse,
)
from app.services.exam_generator import (
    PaperGenError,
    PaperSpec,
    Question as GenQuestion,
    generate_paper,
)

router = APIRouter(prefix="/api/v1", tags=["training"])


async def _commit_training_write(request: Request, db) -> None:
    # 全部变更（含外键与删除关联）实际等待完，再复核登录；失败会回滚本次变更。
    await db.flush()
    await current_login(request, db, lock=True)
    await db.commit()


QUESTION_TYPES = ("single", "multi", "true_false")

# W14 反馈⑨：判断题统一选项与答案（选项 = 正确/错误，答案 = true/false）
TRUE_FALSE_OPTIONS = ["正确", "错误"]
TRUE_FALSE_ANSWERS = ("true", "false")


def normalize_question_payload(
    question_type: str, options: list[str] | None, answer: str | None, *, partial: bool = False
) -> tuple[list[str] | None, str | None]:
    """按题型规范化选项与答案（W14 反馈⑨：答案设置考虑题型）。

    - true_false：选项强制 [正确, 错误]；答案接受 对/正确/A/T/true 等，统一为 true/false。
    - single/multi：答案必须是选项字母（single 1 个字母，multi ≥2 个）。
    partial=True 时（PUT），None 表示「不修改」。
    """
    if question_type == "true_false":
        if answer is None:
            return (None if partial else TRUE_FALSE_OPTIONS), None
        a = answer.strip().upper()
        true_set = {"A", "T", "TRUE", "Y", "YES", "对", "正确"}
        false_set = {"B", "F", "FALSE", "N", "NO", "错", "错误"}
        if a in true_set:
            norm = "true"
        elif a in false_set:
            norm = "false"
        else:
            raise NotFound("判断题答案只允许「正确 / 错误」（也接受 A/B、true/false）")
        return TRUE_FALSE_OPTIONS, norm

    # 选择题：答案按选项数校验为字母
    if answer is not None:
        a = answer.strip().upper().replace(" ", "").replace(",", "")
        if not a or any(ch not in "ABCDEFGH" for ch in a):
            raise NotFound("选择题答案必须是选项字母（如 A 或 ABD）")
        letters = "".join(sorted(set(a)))
        if question_type == "single" and len(letters) != 1:
            raise NotFound("单选题答案只能是一个字母")
        if question_type == "multi" and len(letters) < 2:
            raise NotFound("多选题答案至少 2 个字母（如 AB）")
        return options, letters
    return options, None


# ---------- 课程 ----------

class CourseCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    category: str = Field(default="general", max_length=32)
    description: str | None = Field(default=None, max_length=2000)
    duration_hours: float = Field(default=1, gt=0, le=99)
    # W13 反馈⑬：讲师与内容大纲
    lecturer: str | None = Field(default=None, max_length=64)
    content_outline: str | None = Field(default=None, max_length=8000)


@router.get("/training/courses", response_model=list[dict])
async def list_courses(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    rows = (await db.execute(
        select(TrainingCourse).order_by(TrainingCourse.code)
    )).scalars().all()
    return [{
        "id": c.id, "code": c.code, "name": c.name, "category": c.category,
        "duration_hours": str(c.duration_hours), "status": c.status,
        "description": c.description,
        "lecturer": getattr(c, "lecturer", None),
        "content_outline": getattr(c, "content_outline", None),
    } for c in rows]


@router.get("/training/plans", response_model=list[dict])
async def list_plans(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    """全部培训计划（含草稿/已发布/已取消），供管理端计划表展示。"""
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    rows = (await db.execute(
        select(TrainingPlan, TrainingCourse)
        .join(TrainingCourse, TrainingCourse.id == TrainingPlan.course_id)
        .order_by(TrainingPlan.training_date.desc())
    )).all()
    access = await employee_access(db, principal)
    counts: dict[int, int] = {}
    if rows:
        for plan_id, cnt in (
            await db.execute(
                select(TrainingEnrollment.plan_id, func.count(TrainingEnrollment.id))
                .join(Employee, Employee.id == TrainingEnrollment.employee_id)
                .where(TrainingEnrollment.plan_id.in_([p.id for p, _ in rows]), access.predicate())
                .group_by(TrainingEnrollment.plan_id)
            )
        ).all():
            counts[plan_id] = cnt
    approval_plans = [plan.id for plan, _ in rows if plan.approval_required]
    reserved = {}
    if approval_plans:
        reserved = dict((await db.execute(
            select(TrainingReservation.plan_id, func.count(TrainingReservation.id))
            .join(Employee, Employee.id == TrainingReservation.employee_id)
            .where(TrainingReservation.plan_id.in_(approval_plans), TrainingReservation.status == "held", access.predicate())
            .group_by(TrainingReservation.plan_id))).all())
    # 计划的多课程（W13 反馈⑫）+ 挂接试卷（W14 展示）
    course_names_map: dict[int, list[str]] = {}
    paper_map: dict[int, dict] = {}
    if rows:
        pc_rows = (await db.execute(
            select(TrainingPlanCourse.plan_id, TrainingPlanCourse.course_id, TrainingPlanCourse.sort_no,
                   TrainingCourse.name)
            .join(TrainingCourse, TrainingCourse.id == TrainingPlanCourse.course_id)
            .where(TrainingPlanCourse.plan_id.in_([p.id for p, _ in rows]))
            .order_by(TrainingPlanCourse.plan_id, TrainingPlanCourse.sort_no)
        )).all()
        for plan_id, _cid, _sort, name in pc_rows:
            course_names_map.setdefault(plan_id, []).append(name)
        plan_paper_map = await _get_plan_paper_map(db, [p.id for p, _ in rows])
        for pid, paper in plan_paper_map.items():
            paper_map[pid] = {"paper_id": paper.id, "paper_title": paper.title,
                              "question_count": len(json.loads(paper.question_ids))}
    return [{
        "id": p.id, "course_id": c.id, "course_name": c.name,
        "courses": course_names_map.get(p.id, [c.name]),
        "title": p.title, "training_date": p.training_date.isoformat(),
        "location": p.location, "capacity": p.capacity,
        "enrolled": counts.get(p.id, 0), "approval_required": p.approval_required,
        "reserved_count": reserved.get(p.id, 0),
        "status": p.status,
        "passing_score": p.passing_score,
        "show_question_results": p.show_question_results,
        "max_exam_attempts": getattr(p, "max_exam_attempts", 1),
        "exam_paper": paper_map.get(p.id),
    } for p, c in rows]


@router.post("/training/courses", status_code=201)
async def create_course(
    payload: CourseCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    exists = (await db.execute(
        select(TrainingCourse).where(TrainingCourse.code == payload.code)
    )).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"课程编码「{payload.code}」已存在")
    c = TrainingCourse(
        code=payload.code, name=payload.name, category=payload.category,
        description=payload.description,
        duration_hours=str(payload.duration_hours),
        lecturer=payload.lecturer, content_outline=payload.content_outline,
    )
    db.add(c)
    await _commit_training_write(request, db)
    return {"course_id": c.id, "message": f"课程「{c.name}」已创建（草稿）。"}


@router.post("/training/courses/{course_id}/publish", response_model=dict)
async def publish_course(
    course_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    # 发布同样先等待课程记录，不能让等待期间已失效的登录继续发布。
    c = await db.scalar(select(TrainingCourse).where(TrainingCourse.id == course_id)
        .with_for_update().execution_options(populate_existing=True))
    await current_login(request, db, lock=True)
    if c is None:
        raise NotFound("课程不存在")
    if c.status == "published":
        return {"course_id": c.id, "message": "该课程此前已发布，本次未重复处理。", "idempotent": True}
    c.status = "published"
    await db.commit()
    return {"course_id": c.id, "message": f"课程「{c.name}」已发布。", "idempotent": False}


# ---------- W11：课程/计划/题目 修改与删除（用户反馈⑤） ----------

class CourseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    category: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=1000)
    duration_hours: float | None = Field(default=None, ge=0.5, le=999)
    lecturer: str | None = Field(default=None, max_length=64)
    content_outline: str | None = Field(default=None, max_length=8000)


class PlanUpdate(BaseModel):
    approval_required: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=128)
    training_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    location: str | None = Field(default=None, max_length=128)
    capacity: int | None = Field(default=None, ge=1, le=1000)
    # W14 反馈⑩：考试允许次数（0=不限）
    passing_score: int | None = Field(default=None, ge=0, le=100)
    show_question_results: bool | None = None
    max_exam_attempts: int | None = Field(default=None, ge=0, le=100)


class QuestionUpdate(BaseModel):
    course_id: int | None = None
    question_type: str | None = Field(default=None, pattern="^(single|multi|true_false)$")
    stem: str | None = Field(default=None, min_length=1, max_length=2000)
    options: list[str] | None = Field(default=None, min_length=2, max_length=8)
    answer: str | None = Field(default=None, min_length=1, max_length=64)
    difficulty: int | None = Field(default=None, ge=0, le=3)


@router.put("/training/courses/{course_id}", response_model=dict)
async def update_course(
    course_id: int, payload: CourseUpdate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    # 等其他办理人对同一课程的保存完成后，再核对本次登录是否仍有维护许可。
    c = await db.scalar(select(TrainingCourse).where(TrainingCourse.id == course_id)
        .with_for_update().execution_options(populate_existing=True))
    await current_login(request, db, lock=True)
    if c is None:
        raise NotFound("课程不存在")
    if payload.name is not None:
        c.name = payload.name
    if payload.category is not None:
        c.category = payload.category
    if payload.description is not None:
        c.description = payload.description
    if payload.duration_hours is not None:
        c.duration_hours = str(payload.duration_hours)
    if payload.lecturer is not None:
        c.lecturer = payload.lecturer
    if payload.content_outline is not None:
        c.content_outline = payload.content_outline
    await db.commit()
    return {"course_id": c.id, "message": f"课程「{c.name}」已保存。"}


@router.delete("/training/courses/{course_id}", response_model=dict)
async def delete_course(
    course_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """停用课程。已有培训计划引用时不物理删除（历史要可追溯）。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    c = await db.get(TrainingCourse, course_id)
    if c is None:
        raise NotFound("课程不存在")
    plans = (
        await db.execute(
            select(func.count(TrainingPlan.id)).where(TrainingPlan.course_id == course_id)
        )
    ).scalar_one()
    if plans:
        c.status = "archived"
        await _commit_training_write(request, db)
        return {"message": f"课程「{c.name}」有 {plans} 个培训计划引用，已归档而非删除。"}
    await db.delete(c)
    await _commit_training_write(request, db)
    return {"message": f"课程「{c.name}」已删除。"}


@router.put("/training/plans/{plan_id}", response_model=dict)
async def update_plan(
    plan_id: int, payload: PlanUpdate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.scalar(select(TrainingPlan).where(TrainingPlan.id == plan_id)
        .with_for_update().execution_options(populate_existing=True))
    await current_login(request, db, lock=True)
    if p is None:
        raise NotFound("培训计划不存在")
    if payload.approval_required is not None and payload.approval_required != p.approval_required:
        if await db.scalar(select(TrainingReservation.id).where(
                TrainingReservation.plan_id == p.id, TrainingReservation.status == "held").limit(1)):
            raise seats.conflict("还有待审批的报名，请先处理这些申请，再更改报名方式。")
        p.approval_required = payload.approval_required
    if payload.capacity is not None and payload.capacity < p.capacity and payload.capacity < await seats.occupied(db, p.id):
        raise seats.conflict("新名额少于已报名和已预留的人数，请提高名额。")
    if payload.title is not None:
        p.title = payload.title
    if payload.training_date is not None:
        from datetime import date as _date

        p.training_date = _date.fromisoformat(payload.training_date)
    if payload.location is not None:
        p.location = payload.location
    if payload.capacity is not None:
        p.capacity = payload.capacity
    if payload.passing_score is not None:
        p.passing_score = payload.passing_score
    if payload.show_question_results is not None:
        p.show_question_results = payload.show_question_results
    if payload.max_exam_attempts is not None:
        p.max_exam_attempts = payload.max_exam_attempts
    await db.commit()
    return {"plan_id": p.id, "message": f"培训计划「{p.title}」已保存。"}


@router.delete("/training/plans/{plan_id}", response_model=dict)
async def delete_plan(
    plan_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """取消培训计划（有报名时置 cancelled 而非删除，报名历史保留）。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await seats.locked_plan(db, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    enrolled = (
        await db.execute(
            select(func.count(TrainingEnrollment.id))
            .where(TrainingEnrollment.plan_id == plan_id)
        )
    ).scalar_one()
    history = await db.scalar(select(TrainingReservation.id).where(TrainingReservation.plan_id == plan_id).limit(1))
    if history is not None:
        if await db.scalar(select(TrainingReservation.id).where(
                TrainingReservation.plan_id == plan_id, TrainingReservation.status == "held").limit(1)):
            raise seats.conflict("该计划还有待审批的报名，请先处理后再取消计划。")
        p.status = "cancelled"
        await _commit_training_write(request, db)
        return {"message": f"计划「{p.title}」已取消，原申请和报名记录已保留。"}
    if enrolled:
        p.status = "cancelled"
        await _commit_training_write(request, db)
        return {"message": f"计划「{p.title}」有 {enrolled} 人报名，已取消而非删除。"}
    await db.delete(p)
    await _commit_training_write(request, db)
    return {"message": f"计划「{p.title}」已删除。"}


@router.put("/training/questions/{question_id}", response_model=dict)
async def update_question(
    question_id: int, payload: QuestionUpdate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    q = await db.get(ExamQuestion, question_id)
    if q is None:
        raise NotFound("题目不存在")

    new_type = payload.question_type or q.question_type
    # W14 反馈⑨：按题型规范化（partial 模式：未提供的字段不改）
    current_options = json.loads(q.options) if q.options else None
    norm_options, norm_answer = normalize_question_payload(
        new_type,
        payload.options if payload.options is not None else current_options,
        payload.answer,
        partial=payload.answer is None,
    )
    if new_type in ("single", "multi"):
        opts = norm_options if payload.options is not None or payload.answer is not None else current_options
        if not opts or len(opts) < 2:
            raise NotFound("选择题必须提供至少 2 个选项")

    if payload.question_type is not None:
        q.question_type = payload.question_type
    if payload.stem is not None:
        q.stem = payload.stem
    if payload.options is not None or new_type == "true_false":
        if norm_options is not None:
            q.options = json.dumps(norm_options, ensure_ascii=False)
    if payload.answer is not None and norm_answer is not None:
        q.answer = norm_answer
    if payload.difficulty is not None:
        q.difficulty = payload.difficulty
    if payload.course_id is not None:
        q.course_id = payload.course_id
    await _commit_training_write(request, db)
    return {"question_id": q.id, "message": "题目已保存。"}


@router.delete("/training/questions/{question_id}", response_model=dict)
async def delete_question(
    question_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """停用题目（软删）：已生成的试卷快照仍引用该题，历史要可复现。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    q = await db.get(ExamQuestion, question_id)
    if q is None:
        raise NotFound("题目不存在")
    q.status = "inactive"
    await _commit_training_write(request, db)
    return {"message": "题目已停用（已有试卷保存时的内容不受影响）。"}


# ---------- 培训计划与报名 ----------

class PlanCreate(BaseModel):
    approval_required: bool = False
    course_id: int = Field(description="首课程（兼容旧契约）")
    course_ids: list[int] | None = Field(
        default=None, max_length=50,
        description="计划包含的全部课程 id；传入时以本字段为准（W13 反馈⑫：一个计划多门课程）",
    )
    title: str = Field(min_length=1, max_length=128)
    training_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    location: str | None = Field(default=None, max_length=128)
    capacity: int = Field(default=50, ge=1, le=1000)
    # W14 反馈⑩：考试允许次数（0=不限）
    passing_score: int = Field(default=60, ge=0, le=100)
    show_question_results: bool = False
    max_exam_attempts: int = Field(default=1, ge=0, le=100,
                                   description="允许考试次数，0=不限次数")


async def _sync_plan_courses(db, plan_id: int, course_ids: list[int]) -> None:
    """同步计划的课程列表（覆盖写，幂等）。"""
    from sqlalchemy import delete

    await db.execute(
        delete(TrainingPlanCourse).where(TrainingPlanCourse.plan_id == plan_id)
    )
    for sort_no, cid in enumerate(dict.fromkeys(course_ids)):
        db.add(TrainingPlanCourse(plan_id=plan_id, course_id=cid, sort_no=sort_no))


async def _plan_course_ids(db, plan_id: int) -> list[int]:
    rows = (await db.execute(
        select(TrainingPlanCourse.course_id)
        .where(TrainingPlanCourse.plan_id == plan_id)
        .order_by(TrainingPlanCourse.sort_no)
    )).scalars().all()
    return list(rows)


@router.post("/training/plans", status_code=201)
async def create_plan(
    payload: PlanCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    course_ids = payload.course_ids if payload.course_ids else [payload.course_id]
    if payload.course_id not in course_ids:
        course_ids = [payload.course_id] + course_ids
    # 校验全部课程：存在且已发布
    course_rows = (await db.execute(
        select(TrainingCourse).where(TrainingCourse.id.in_(course_ids))
    )).scalars().all()
    by_id = {c.id: c for c in course_rows}
    missing = [cid for cid in course_ids if cid not in by_id]
    if missing:
        raise NotFound(f"课程不存在：{missing}")
    unpublished = [by_id[cid].name for cid in course_ids if by_id[cid].status != "published"]
    if unpublished:
        raise NotFound(f"以下课程尚未发布，不能排入培训计划：{unpublished}")
    from datetime import date as _date

    p = TrainingPlan(
        course_id=course_ids[0], title=payload.title,
        training_date=_date.fromisoformat(payload.training_date),
        location=payload.location, capacity=payload.capacity, approval_required=payload.approval_required,
        passing_score=payload.passing_score, show_question_results=payload.show_question_results,
        max_exam_attempts=payload.max_exam_attempts,
    )
    db.add(p)
    await db.flush()
    await _sync_plan_courses(db, p.id, course_ids)
    await _commit_training_write(request, db)
    return {"plan_id": p.id, "message": f"培训计划「{p.title}」已创建（{len(course_ids)} 门课程，草稿）。"}


@router.post("/training/plans/{plan_id}/publish", response_model=dict)
async def publish_plan(
    plan_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if p.status in ("published", "closed", "done"):
        return {"plan_id": p.id, "message": "该计划此前已发布，本次未重复处理。", "idempotent": True}
    p.status = "published"
    await _commit_training_write(request, db)
    return {"plan_id": p.id, "message": f"计划「{p.title}」已发布，员工可报名。", "idempotent": False}


@router.post("/training/plans/{plan_id}/enroll", status_code=201)
async def enroll(
    plan_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
    employee_id: int = Query(...),
) -> dict:
    """报名（或由 HR 代报）。满员拒绝；重复报名幂等提示。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    # 先等待业务资料，再复核登录；等待期间收权不能继续使用旧登录代报名。
    await lock_employees(db, [employee_id], no_key=True)
    p = await db.scalar(select(TrainingPlan).where(TrainingPlan.id == plan_id)
        .with_for_update().execution_options(populate_existing=True))
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    emp = await access.employee(db, employee_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if p.status != "published":
        raise NotFound("该计划当前不在报名期")

    exists = (await db.execute(
        select(TrainingEnrollment).where(
            TrainingEnrollment.plan_id == plan_id,
            TrainingEnrollment.employee_id == employee_id,
        )
    )).scalar_one_or_none()
    if exists is not None:
        return {"enrollment_id": exists.id, "message": "该员工已报名，本次未重复处理。", "idempotent": True}

    if p.approval_required:
        raise seats.conflict("这项培训需要审批，请员工在培训工作台提交报名申请。")
    count = (await db.execute(
        select(func.count(TrainingEnrollment.id)).where(
            TrainingEnrollment.plan_id == plan_id)
    )).scalar_one()
    if count >= p.capacity:
        raise NotFound(
            f"报名人数已满（{count}/{p.capacity}）。可提高名额上限或新开一场。"
        )
    e = TrainingEnrollment(plan_id=plan_id, employee_id=employee_id)
    db.add(e)
    await db.commit()
    return {"enrollment_id": e.id, "message": f"「{emp.name}」报名成功（{count + 1}/{p.capacity}）。"}


@router.get("/training/plans/{plan_id}/enrollments", response_model=list[dict])
async def list_enrollments(
    plan_id: int, db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    access = await employee_access(db, principal)
    rows = (await db.execute(
        select(TrainingEnrollment, Employee)
        .join(Employee, Employee.id == TrainingEnrollment.employee_id)
        .where(TrainingEnrollment.plan_id == plan_id, access.predicate())
        .order_by(TrainingEnrollment.id)
    )).all()
    return [{
        "enrollment_id": e.id, "employee_id": emp.id,
        "employee_no": emp.employee_no, "employee_name": emp.name,
        "status": e.status, "score": e.score,
    } for e, emp in rows]


async def _exam_history(db, plan, employee_id):
    from app.services.training_exams import attempt_result, exam_progress
    attempts = (await db.scalars(select(TrainingExamAttempt).where(
        TrainingExamAttempt.plan_id == plan.id,
        TrainingExamAttempt.employee_id == employee_id,
        TrainingExamAttempt.submitted_at.is_not(None),
    ).order_by(TrainingExamAttempt.id.desc()))).all()
    return {**await exam_progress(db, plan, employee_id),
            "attempts": [attempt_result(item, plan.show_question_results) for item in attempts]}


@router.get("/training/enrollments/{enrollment_id}/exam-history")
async def enrollment_exam(enrollment_id: int, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    access = await employee_access(db, principal)
    entry = await access.record(db, TrainingEnrollment, enrollment_id, "报名记录不存在或无权查看")
    return await _exam_history(db, await db.get(TrainingPlan, entry.plan_id), entry.employee_id)


class ExtraExamAttempt(BaseModel):
    attempt_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=300)


@router.post("/training/enrollments/{enrollment_id}/exam-retry")
async def allow_exam_retry(enrollment_id: int, payload: ExtraExamAttempt, request: Request,
                           db: DbSession, principal: CurrentPrincipal):
    from app.api.auth import ApiError
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    reason = payload.reason.strip()
    if not reason:
        raise ApiError("RETRY_REASON_REQUIRED", "请填写增加补考机会的原因。", 422)
    access = await employee_access(db, principal)
    entry = await access.record(db, TrainingEnrollment, enrollment_id, "报名记录不存在或无权处理")
    await lock_employees(db, [entry.employee_id], no_key=True)
    plan = await seats.locked_plan(db, entry.plan_id)
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    entry = await access.record(db, TrainingEnrollment, enrollment_id, "报名记录不存在或无权处理")
    history = await _exam_history(db, plan, entry.employee_id)
    latest = next(iter(history["attempts"]), None)
    if not latest or latest["attempt_id"] != payload.attempt_id:
        raise ApiError("EXAM_ATTEMPT_CHANGED", "考试记录已更新，请重新查看成绩。", 409)
    if await db.scalar(select(TrainingExamRetry.id).where(TrainingExamRetry.attempt_id == payload.attempt_id)):
        return {"message": "这次补考机会已经登记。"}
    if latest["passed"] is not False or history["exam_passed"] or history["attempts_left"] != 0:
        raise ApiError("EXAM_RETRY_UNAVAILABLE", "仅在员工未通过考试且已用完次数时，可以增加一次补考。", 409)
    db.add(TrainingExamRetry(attempt_id=payload.attempt_id, actor_id=principal.user_id, reason=reason))
    await _commit_training_write(request, db)
    return {"message": "已为这名员工增加一次补考机会。"}


@router.post("/training/enrollments/{enrollment_id}/record", response_model=dict)
async def record_result(
    enrollment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
    status: str = Query(pattern="^(attended|absent|completed)$"),
    score: int | None = Query(default=None, ge=0, le=100),
) -> dict:
    """记录出勤/成绩。completed 必须带分数。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    access = await employee_access(db, principal)
    e = await access.record(db, TrainingEnrollment, enrollment_id, "报名记录不存在或无权处理")
    await lock_employees(db, [e.employee_id], no_key=True)
    await db.scalar(select(TrainingEnrollment).where(TrainingEnrollment.id == enrollment_id)
        .with_for_update().execution_options(populate_existing=True))
    # 成绩记录也可能等候其他办理人保存；等待结束后核对当前登录及人员范围。
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    e = await access.record(db, TrainingEnrollment, enrollment_id, "报名记录不存在或无权处理")
    if status == "completed" and score is None:
        raise NotFound("标记「已完成」必须提供成绩（0-100）")
    e.status = status
    e.score = score
    await db.commit()
    return {"enrollment_id": e.id, "status": status, "score": score,
            "message": "培训记录已更新。"}


# ---------- 题库 ----------

class QuestionCreate(BaseModel):
    course_id: int | None = None
    question_type: str = Field(pattern="^(single|multi|true_false)$")
    stem: str = Field(min_length=1, max_length=2000)
    options: list[str] | None = None
    answer: str = Field(min_length=1, max_length=64)
    difficulty: int = Field(default=1, ge=1, le=3)


@router.post("/training/questions", status_code=201)
async def create_question(
    payload: QuestionCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    # W14 反馈⑨：按题型规范化（判断题选项强制 正确/错误、答案 true/false；
    # 选择题答案按字母校验）
    norm_options, norm_answer = normalize_question_payload(
        payload.question_type, payload.options, payload.answer, partial=False
    )
    if payload.question_type in ("single", "multi") and (
        not norm_options or len(norm_options) < 2
    ):
        raise NotFound("选择题必须提供至少 2 个选项")
    q = ExamQuestion(
        course_id=payload.course_id,
        question_type=payload.question_type, stem=payload.stem,
        options=json.dumps(norm_options, ensure_ascii=False) if norm_options else None,
        answer=norm_answer or "", difficulty=payload.difficulty,
    )
    db.add(q)
    await _commit_training_write(request, db)
    return {"question_id": q.id, "message": "题目已录入。"}


@router.get("/training/questions", response_model=list[dict])
async def list_questions(
    db: DbSession, principal: CurrentPrincipal,
    course_id: int | None = Query(default=None),
) -> list[dict]:
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    stmt = select(ExamQuestion).where(ExamQuestion.status == "active")
    if course_id:
        stmt = stmt.where(ExamQuestion.course_id == course_id)
    rows = (await db.execute(stmt.order_by(ExamQuestion.id))).scalars().all()
    # W12：带出课程名与答案（管理端题库要能核对答案；员工端不经过此接口）
    course_ids = {q.course_id for q in rows if q.course_id}
    name_map: dict[int, str] = {}
    if course_ids:
        for c in (await db.execute(
            select(TrainingCourse).where(TrainingCourse.id.in_(course_ids))
        )).scalars().all():
            name_map[c.id] = c.name
    return [{
        "id": q.id, "course_id": q.course_id,
        "course_name": name_map.get(q.course_id) if q.course_id else None,
        "question_type": q.question_type, "stem": q.stem,
        "options": json.loads(q.options) if q.options else None,
        "answer": q.answer,
        "difficulty": q.difficulty,
    } for q in rows]


# ---------- 组卷 ----------

class PaperGenRequest(BaseModel):
    course_id: int
    title: str = Field(min_length=1, max_length=128)
    # {"single": {"1": 3, "2": 3}, "true_false": {"0": 5}}
    quotas: dict[str, dict[str, int]]
    seed: int | None = Field(default=None, ge=0,
                             description="留空自动生成；传入可复现同一张卷")


@router.post("/training/papers/generate", status_code=201)
async def generate_paper_api(
    payload: PaperGenRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """组卷：按配额抽题并落库快照。同 seed 复现同一张卷。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    c = await db.get(TrainingCourse, payload.course_id)
    if c is None:
        raise NotFound("课程不存在")

    rows = (await db.execute(
        select(ExamQuestion).where(
            ExamQuestion.status == "active",
            (ExamQuestion.course_id == payload.course_id)
            | (ExamQuestion.course_id.is_(None)),
        )
    )).scalars().all()
    pool = [
        GenQuestion(id=q.id, question_type=q.question_type,
                    difficulty=q.difficulty, status=q.status)
        for q in rows
    ]
    spec = PaperSpec(quotas={
        t: {int(d): n for d, n in by_diff.items()}
        for t, by_diff in payload.quotas.items()
    })

    if payload.seed is not None:
        seed = payload.seed
    else:
        max_id = (await db.execute(
            select(func.max(ExamPaper.id))
        )).scalar_one() or 0
        seed = abs(max_id * 7919 + payload.course_id * 104729
                   + len(payload.title)) % (2 ** 31)

    try:
        ids, used_seed = generate_paper(pool, spec, seed=seed)
    except PaperGenError as e:
        raise NotFound(e.message)

    paper = ExamPaper(
        course_id=payload.course_id, title=payload.title,
        question_ids=json.dumps(ids), seed=used_seed,
        source="random",
    )
    db.add(paper)
    await _commit_training_write(request, db)
    return {
        "paper_id": paper.id, "seed": used_seed, "question_count": len(ids),
        "question_ids": ids,
        "message": f"试卷「{payload.title}」已生成（{len(ids)} 题，seed={used_seed}）。"
                   f"同 seed 可复现同一张卷。",
    }


# ---------- W14 反馈⑧：手动创建固定试卷 + 试卷编辑 ----------

class PaperManualCreate(BaseModel):
    course_id: int
    title: str = Field(min_length=1, max_length=128)
    question_ids: list[int] = Field(min_length=1, max_length=200,
                                    description="按顺序排列的题目 id（试卷题序）")


class PaperUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=128)
    question_ids: list[int] | None = Field(default=None, min_length=1, max_length=200)


@router.post("/training/papers/manual", status_code=201)
async def create_paper_manual(
    payload: PaperManualCreate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """手动创建固定试卷（反馈⑧）：自选题目与题序，seed=0（非随机卷）。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    c = await db.get(TrainingCourse, payload.course_id)
    if c is None:
        raise NotFound("课程不存在")
    unique_ids = list(dict.fromkeys(payload.question_ids))
    rows = (await db.execute(
        select(ExamQuestion).where(
            ExamQuestion.id.in_(unique_ids), ExamQuestion.status == "active",
        )
    )).scalars().all()
    found = {q.id for q in rows}
    missing = [qid for qid in unique_ids if qid not in found]
    if missing:
        raise NotFound(f"以下题目不存在或已停用：{missing}")
    paper = ExamPaper(
        course_id=payload.course_id, title=payload.title,
        question_ids=json.dumps(unique_ids), seed=0, source="manual",
    )
    db.add(paper)
    await _commit_training_write(request, db)
    return {
        "paper_id": paper.id, "question_count": len(unique_ids),
        "message": f"固定试卷「{payload.title}」已创建（{len(unique_ids)} 题）。",
    }


@router.put("/training/papers/{paper_id}", response_model=dict)
async def update_paper(
    paper_id: int, payload: PaperUpdate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """编辑试卷（反馈⑧：随机卷也可编辑）：改标题 / 调整题单（增删改题序）。

    已被计划挂接也能改——快照语义是「题库变更不影响已建卷」，
    编辑试卷本身就是显式变更快照。
    """
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.get(ExamPaper, paper_id)
    if p is None:
        raise NotFound("试卷不存在")
    if payload.title is not None:
        p.title = payload.title
    if payload.question_ids is not None:
        unique_ids = list(dict.fromkeys(payload.question_ids))
        rows = (await db.execute(
            select(ExamQuestion).where(ExamQuestion.id.in_(unique_ids))
        )).scalars().all()
        found = {q.id for q in rows}
        missing = [qid for qid in unique_ids if qid not in found]
        if missing:
            raise NotFound(f"以下题目不存在（或为已停用/已删除的历史题目）：{missing}")
        p.question_ids = json.dumps(unique_ids)
    await _commit_training_write(request, db)
    count = len(json.loads(p.question_ids))
    return {"paper_id": p.id, "question_count": count,
            "message": f"试卷「{p.title}」已保存（{count} 题）。"}


@router.get("/training/papers/{paper_id}", response_model=dict)
async def get_paper(
    paper_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    p = await db.get(ExamPaper, paper_id)
    if p is None:
        raise NotFound("试卷不存在")
    ids = json.loads(p.question_ids)
    rows = (await db.execute(
        select(ExamQuestion).where(ExamQuestion.id.in_(ids))
    )).scalars().all()
    by_id = {q.id: q for q in rows}
    # 返回时按试卷快照顺序；答案不下发到列表接口（阅卷时后端判）
    questions = []
    for qid in ids:
        q = by_id.get(qid)
        if q is None:
            continue
        questions.append({
            "id": q.id, "question_type": q.question_type, "stem": q.stem,
            "options": json.loads(q.options) if q.options else None,
            "difficulty": q.difficulty,
        })
    return {
        "paper_id": p.id, "title": p.title, "seed": p.seed,
        "source": getattr(p, "source", None) or "random",
        "question_count": len(ids), "questions": questions,
    }


@router.get("/training/papers", response_model=list[dict])
async def list_papers(
    db: DbSession, principal: CurrentPrincipal,
    course_id: int | None = Query(default=None),
) -> list[dict]:
    """试卷列表（W12 用户反馈④：组卷后能看到试卷）。

    只回列表元信息；题目明细走 /training/papers/{id}。
    """
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    stmt = select(ExamPaper).order_by(ExamPaper.id.desc())
    if course_id:
        stmt = stmt.where(ExamPaper.course_id == course_id)
    rows = (await db.execute(stmt.limit(200))).scalars().all()
    course_ids = {p.course_id for p in rows}
    name_map: dict[int, str] = {}
    if course_ids:
        for c in (await db.execute(
            select(TrainingCourse).where(TrainingCourse.id.in_(course_ids))
        )).scalars().all():
            name_map[c.id] = c.name
    return [{
        "id": p.id, "title": p.title, "course_id": p.course_id,
        "course_name": name_map.get(p.course_id),
        "question_count": len(json.loads(p.question_ids)),
        "seed": p.seed,
        "source": getattr(p, "source", None) or "random",
        "created_at": p.created_at.isoformat() if p.created_at else None,
    } for p in rows]


# ---------- W13 反馈⑫⑬：计划挂接试卷 + 员工考试 ----------

class PlanPaperSet(BaseModel):
    paper_id: int = Field(description="挂接到计划的试卷")


@router.put("/training/plans/{plan_id}/paper", response_model=dict)
async def set_plan_paper(
    plan_id: int, payload: PlanPaperSet, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """为培训计划挂接考试试卷（员工端「开始考试」入口的依据）。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    paper = await db.get(ExamPaper, payload.paper_id)
    if paper is None:
        raise NotFound("试卷不存在")
    # 试卷的课程必须是计划课程之一
    pc_rows = (await db.execute(
        select(TrainingPlanCourse.course_id).where(TrainingPlanCourse.plan_id == plan_id)
    )).scalars().all()
    if paper.course_id not in set(pc_rows):
        raise NotFound("试卷所属课程不在该计划的课程列表中，请先调整计划课程或换一张试卷。")
    link = await db.scalar(select(PlanExamPaper).where(PlanExamPaper.plan_id == plan_id))
    if link is not None:
        link.paper_id = paper.id
    else:
        db.add(PlanExamPaper(plan_id=plan_id, paper_id=paper.id))
    await _commit_training_write(request, db)
    return {"plan_id": plan_id, "paper_id": paper.id,
            "message": f"已为计划「{p.title}」挂接试卷「{paper.title}」。"}


async def _get_plan_paper_map(db, plan_ids: list[int]) -> dict[int, ExamPaper]:
    """plan_id -> 挂接的 ExamPaper（经关联表）。"""
    if not plan_ids:
        return {}
    from app.models.training import PlanExamPaper

    rows = (await db.execute(
        select(PlanExamPaper, ExamPaper)
        .join(ExamPaper, ExamPaper.id == PlanExamPaper.paper_id)
        .where(PlanExamPaper.plan_id.in_(plan_ids))
    )).all()
    return {pe.plan_id: paper for pe, paper in rows}


@router.get("/training/plans/{plan_id}/exam-paper", response_model=dict)
async def get_plan_paper(
    plan_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """查看计划挂接的试卷元信息（不含答案）。"""
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    m = await _get_plan_paper_map(db, [plan_id])
    paper = m.get(plan_id)
    if paper is None:
        raise NotFound("该计划还没有挂接考试试卷。")
    return {
        "paper_id": paper.id, "title": paper.title,
        "question_count": len(json.loads(paper.question_ids)),
    }
