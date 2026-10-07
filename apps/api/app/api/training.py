"""W7 培训管理 API：课程、计划、报名、题库、组卷。

权限：training:read / training:write。
组卷是发布试卷前的"试组"——同参数可重复生成（seed 复现），
生成的试卷落库存快照，之后题库变更不影响已生成试卷。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.system import Employee
from app.models.training import (
    ExamPaper,
    ExamQuestion,
    TrainingCourse,
    TrainingEnrollment,
    TrainingPlan,
)
from app.services.exam_generator import (
    PaperGenError,
    PaperSpec,
    Question as GenQuestion,
    generate_paper,
)

router = APIRouter(prefix="/api/v1", tags=["training"])

QUESTION_TYPES = ("single", "multi", "true_false")


# ---------- 课程 ----------

class CourseCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    category: str = Field(default="general", max_length=32)
    description: str | None = Field(default=None, max_length=2000)
    duration_hours: float = Field(default=1, gt=0, le=99)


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
    counts: dict[int, int] = {}
    if rows:
        for plan_id, cnt in (
            await db.execute(
                select(TrainingEnrollment.plan_id, func.count(TrainingEnrollment.id))
                .where(TrainingEnrollment.plan_id.in_([p.id for p, _ in rows]))
                .group_by(TrainingEnrollment.plan_id)
            )
        ).all():
            counts[plan_id] = cnt
    return [{
        "id": p.id, "course_id": c.id, "course_name": c.name,
        "title": p.title, "training_date": p.training_date.isoformat(),
        "location": p.location, "capacity": p.capacity,
        "enrolled": counts.get(p.id, 0),
        "status": p.status,
    } for p, c in rows]


@router.post("/training/courses", status_code=201)
async def create_course(
    payload: CourseCreate, db: DbSession, principal: CurrentPrincipal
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
    )
    db.add(c)
    await db.commit()
    return {"course_id": c.id, "message": f"课程「{c.name}」已创建（草稿）。"}


@router.post("/training/courses/{course_id}/publish", response_model=dict)
async def publish_course(
    course_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    c = await db.get(TrainingCourse, course_id)
    if c is None:
        raise NotFound("课程不存在")
    if c.status == "published":
        return {"course_id": c.id, "message": "该课程此前已发布（幂等）。", "idempotent": True}
    c.status = "published"
    await db.commit()
    return {"course_id": c.id, "message": f"课程「{c.name}」已发布。", "idempotent": False}


# ---------- W11：课程/计划/题目 修改与删除（用户反馈⑤） ----------

class CourseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    category: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=1000)
    duration_hours: float | None = Field(default=None, ge=0.5, le=999)


class PlanUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=128)
    training_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    location: str | None = Field(default=None, max_length=128)
    capacity: int | None = Field(default=None, ge=1, le=1000)


class QuestionUpdate(BaseModel):
    course_id: int | None = None
    question_type: str | None = Field(default=None, pattern="^(single|multi|true_false)$")
    stem: str | None = Field(default=None, min_length=1, max_length=2000)
    options: list[str] | None = Field(default=None, min_length=2, max_length=8)
    answer: str | None = Field(default=None, min_length=1, max_length=64)
    difficulty: int | None = Field(default=None, ge=0, le=3)


@router.put("/training/courses/{course_id}", response_model=dict)
async def update_course(
    course_id: int, payload: CourseUpdate, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    c = await db.get(TrainingCourse, course_id)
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
    await db.commit()
    return {"course_id": c.id, "message": f"课程「{c.name}」已保存。"}


@router.delete("/training/courses/{course_id}", response_model=dict)
async def delete_course(
    course_id: int, db: DbSession, principal: CurrentPrincipal,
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
        await db.commit()
        return {"message": f"课程「{c.name}」有 {plans} 个培训计划引用，已归档而非删除。"}
    await db.delete(c)
    await db.commit()
    return {"message": f"课程「{c.name}」已删除。"}


@router.put("/training/plans/{plan_id}", response_model=dict)
async def update_plan(
    plan_id: int, payload: PlanUpdate, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if payload.title is not None:
        p.title = payload.title
    if payload.training_date is not None:
        from datetime import date as _date

        p.training_date = _date.fromisoformat(payload.training_date)
    if payload.location is not None:
        p.location = payload.location
    if payload.capacity is not None:
        p.capacity = payload.capacity
    await db.commit()
    return {"plan_id": p.id, "message": f"培训计划「{p.title}」已保存。"}


@router.delete("/training/plans/{plan_id}", response_model=dict)
async def delete_plan(
    plan_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """取消培训计划（有报名时置 cancelled 而非删除，报名历史保留）。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    enrolled = (
        await db.execute(
            select(func.count(TrainingEnrollment.id))
            .where(TrainingEnrollment.plan_id == plan_id)
        )
    ).scalar_one()
    if enrolled:
        p.status = "cancelled"
        await db.commit()
        return {"message": f"计划「{p.title}」有 {enrolled} 人报名，已取消而非删除。"}
    await db.delete(p)
    await db.commit()
    return {"message": f"计划「{p.title}」已删除。"}


@router.put("/training/questions/{question_id}", response_model=dict)
async def update_question(
    question_id: int, payload: QuestionUpdate, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    q = await db.get(ExamQuestion, question_id)
    if q is None:
        raise NotFound("题目不存在")

    new_type = payload.question_type or q.question_type
    new_answer = payload.answer or q.answer
    new_options = (
        json.dumps(payload.options, ensure_ascii=False)
        if payload.options is not None else q.options
    )
    if new_type in ("single", "multi"):
        opts = json.loads(new_options) if new_options else None
        if not opts or len(opts) < 2:
            raise NotFound("选择题必须提供至少 2 个选项")
    if new_type == "multi" and len(new_answer) < 2:
        raise NotFound("多选题答案至少 2 个字母（如 AB）")

    if payload.question_type is not None:
        q.question_type = payload.question_type
    if payload.stem is not None:
        q.stem = payload.stem
    if payload.options is not None:
        q.options = new_options
    if payload.answer is not None:
        q.answer = payload.answer
    if payload.difficulty is not None:
        q.difficulty = payload.difficulty
    if payload.course_id is not None:
        q.course_id = payload.course_id
    await db.commit()
    return {"question_id": q.id, "message": "题目已保存。"}


@router.delete("/training/questions/{question_id}", response_model=dict)
async def delete_question(
    question_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """停用题目（软删）：已生成的试卷快照仍引用该题，历史要可复现。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    q = await db.get(ExamQuestion, question_id)
    if q is None:
        raise NotFound("题目不存在")
    q.status = "inactive"
    await db.commit()
    return {"message": "题目已停用（已有试卷快照不受影响）。"}


# ---------- 培训计划与报名 ----------

class PlanCreate(BaseModel):
    course_id: int
    title: str = Field(min_length=1, max_length=128)
    training_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    location: str | None = Field(default=None, max_length=128)
    capacity: int = Field(default=50, ge=1, le=1000)


@router.post("/training/plans", status_code=201)
async def create_plan(
    payload: PlanCreate, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    c = await db.get(TrainingCourse, payload.course_id)
    if c is None:
        raise NotFound("课程不存在")
    if c.status != "published":
        raise NotFound("课程尚未发布，不能排培训计划")
    from datetime import date as _date

    p = TrainingPlan(
        course_id=c.id, title=payload.title,
        training_date=_date.fromisoformat(payload.training_date),
        location=payload.location, capacity=payload.capacity,
    )
    db.add(p)
    await db.commit()
    return {"plan_id": p.id, "message": f"培训计划「{p.title}」已创建（草稿）。"}


@router.post("/training/plans/{plan_id}/publish", response_model=dict)
async def publish_plan(
    plan_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if p.status in ("published", "closed", "done"):
        return {"plan_id": p.id, "message": "该计划此前已发布（幂等）。", "idempotent": True}
    p.status = "published"
    await db.commit()
    return {"plan_id": p.id, "message": f"计划「{p.title}」已发布，员工可报名。", "idempotent": False}


@router.post("/training/plans/{plan_id}/enroll", status_code=201)
async def enroll(
    plan_id: int, db: DbSession, principal: CurrentPrincipal,
    employee_id: int = Query(...),
) -> dict:
    """报名（或由 HR 代报）。满员拒绝；重复报名幂等提示。"""
    if not principal.has_permission("training:read"):
        raise Forbidden("training:read")
    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    if p.status != "published":
        raise NotFound("该计划当前不在报名期")
    emp = await db.get(Employee, employee_id)
    if emp is None:
        raise NotFound("员工不存在")

    exists = (await db.execute(
        select(TrainingEnrollment).where(
            TrainingEnrollment.plan_id == plan_id,
            TrainingEnrollment.employee_id == employee_id,
        )
    )).scalar_one_or_none()
    if exists is not None:
        return {"enrollment_id": exists.id, "message": "该员工已报名（幂等）。", "idempotent": True}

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
    rows = (await db.execute(
        select(TrainingEnrollment, Employee)
        .join(Employee, Employee.id == TrainingEnrollment.employee_id)
        .where(TrainingEnrollment.plan_id == plan_id)
        .order_by(TrainingEnrollment.id)
    )).all()
    return [{
        "enrollment_id": e.id, "employee_id": emp.id,
        "employee_no": emp.employee_no, "employee_name": emp.name,
        "status": e.status, "score": e.score,
    } for e, emp in rows]


@router.post("/training/enrollments/{enrollment_id}/record", response_model=dict)
async def record_result(
    enrollment_id: int, db: DbSession, principal: CurrentPrincipal,
    status: str = Query(pattern="^(attended|absent|completed)$"),
    score: int | None = Query(default=None, ge=0, le=100),
) -> dict:
    """记录出勤/成绩。completed 必须带分数。"""
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    e = await db.get(TrainingEnrollment, enrollment_id)
    if e is None:
        raise NotFound("报名记录不存在")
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
    payload: QuestionCreate, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("training:write"):
        raise Forbidden("training:write")
    if payload.question_type in ("single", "multi") and (
        not payload.options or len(payload.options) < 2
    ):
        raise NotFound("选择题必须提供至少 2 个选项")
    if payload.question_type == "multi" and len(payload.answer) < 2:
        raise NotFound("多选题答案至少 2 个字母（如 AB）")
    q = ExamQuestion(
        course_id=payload.course_id,
        question_type=payload.question_type, stem=payload.stem,
        options=json.dumps(payload.options, ensure_ascii=False) if payload.options else None,
        answer=payload.answer, difficulty=payload.difficulty,
    )
    db.add(q)
    await db.commit()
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
    payload: PaperGenRequest, db: DbSession, principal: CurrentPrincipal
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
    )
    db.add(paper)
    await db.commit()
    return {
        "paper_id": paper.id, "seed": used_seed, "question_count": len(ids),
        "question_ids": ids,
        "message": f"试卷「{payload.title}」已生成（{len(ids)} 题，seed={used_seed}）。"
                   f"同 seed 可复现同一张卷。",
    }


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
        "created_at": p.created_at.isoformat() if p.created_at else None,
    } for p in rows]
