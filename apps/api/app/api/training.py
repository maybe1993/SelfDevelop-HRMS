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
    return [{
        "id": q.id, "course_id": q.course_id,
        "question_type": q.question_type, "stem": q.stem,
        "options": json.loads(q.options) if q.options else None,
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
