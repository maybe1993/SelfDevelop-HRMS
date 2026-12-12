"""算薪任务 API：试算、锁定、调整单。

对应 docs/design/payroll-engine.md §8。

两条硬约束在这里落地：
- **锁定后只增不改**：锁定接口只改 status，绝不碰任何金额；
  更正可按人重开并另存新版本，补发或扣回用调整单追加。
- **幂等**：同方案同月的正常试算和按范围登记的补算分别复用既有任务，
  个税台账只在锁定时累加一次。

易用性：每次操作返回人话消息说明"做了什么、为什么"，
并明确指出"重算是安全的，不会重复累加"。
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from typing import Literal
from app.core.employment_dates import employment_day
from app.services.payroll_employment import (
    attendance_rows as payroll_attendance_rows, employment_context, ensure_payroll_sources,
    explicit_pay_end, last_pay_day, period_fields,
)
from app.services.payroll_attendance_periods import attendance_windows, statement_dates
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_payroll import explanation as annual_explanation

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, insert, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode, payroll_management_view, require_visible
from app.services.exempt_attendance_result import payroll_explanation
from app.services.payroll_rate_segments import explanation as salary_rate_explanation
from app.services.payroll_rate_segments import management_explanation as salary_management_explanation
from app.services.piecework import explanation as piecework_explanation
from app.services.secondment import has_split_windows, require_whole_payroll, split_payroll_predicate
from app.models.attendance import DailyAttendance, WorkCalendar
from app.models.hr import SalaryProfile
from app.models.payroll import (
    PayrollAdjustment,
    PayrollCurrentDetail,
    PayrollDetail,
    PayrollDetailItem,
    PayrollTask,
    PayslipIssue,
    SalaryItem,
    SalaryScheme,
    TaxLedger,
)
from app.models.system import Employee
from app.services.insurance import InsuranceConfigError
from app.services.insurance_coverage import monthly_contributions
from app.services.payroll_contribution_basis import (
    payroll_amounts, review_message as contribution_review,
    review_messages as contribution_messages, snapshot as contribution_snapshot,
)
from app.services.payroll_current_detail import current_payroll_detail
from app.services.payroll_day_count import resolve_day_count
from app.services.payroll_insurance import PayrollBasisError
from app.services.payroll_inputs import (
    aggregate_attendance,
    period_bounds,
)
from app.services.payroll_calc import (
    FIELD_SPECS,
    PayrollRuleError,
    SalaryItem as CalcItem,
    collect_references,
    run_payroll,
    validate_fields,
    validate_graph,
)
from app.services.payroll_payslip import (
    PayslipRuleError,
    assert_can_issue,
    issue_decision,
)
from app.services.payroll_state import (
    DETAIL_LOCKED, TASK_CALCULATED, TASK_DRAFT, TASK_LOCKED,
    PayrollStateError, assert_can_lock, idempotency_key, net_after_adjustments,
    validate_adjustment,
)

router = APIRouter(prefix="/api/v1", tags=["payroll"])


async def _recheck_payroll_management_write(
    request, db, principal, *, employee_ids=None, message="工资单不存在或无权访问",
):
    # 唯一键、外键和目标行的实际写入等待全部结束后，才可核对并提交。
    await db.flush()
    await current_login(request, db, lock=True)
    require_visible(principal, 'payroll:view_amount', 'payroll')
    if employee_ids is not None:
        if principal.employee_id is not None:
            await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                            .execution_options(populate_existing=True))
        access = await employee_access(db, principal)
        await access.require_ids(db, employee_ids, message)


async def _recheck_payslip_confirmation(request, db, principal, employee_id):
    await db.flush()
    _, user = await current_login(request, db, lock=True)
    _require_payslip_access(principal)
    if user.id != principal.user_id or user.employee_id is None or user.employee_id != employee_id:
        raise NotFound("工资条不存在")


# ---------- Schemas ----------
class CalculateRequest(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="算薪期间 YYYY-MM")
    scheme_id: int
    employee_ids: list[int] | None = Field(
        default=None, description="为空表示全部所选期间有任职的员工，仍须有相应人员范围权限"
    )


class AdjustmentRequest(BaseModel):
    expected_last_adjustment_id: int | None = Field(default=None, ge=0, strict=True)
    adjust_type: str = Field(pattern="^(supplement|reversal|correction)$")
    amount: Decimal
    reason: str = Field(min_length=1, max_length=500)


class SickLeaveReviewDayRequest(BaseModel):
    date: date
    attendance_ref: str = Field(pattern=r'^[0-9a-f]{64}$')
    duration_mode: Literal['none', 'continuous', 'calendar_year']
    duration_days: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    duration_ref: str | None = Field(default=None, max_length=500)
    already_paid: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    paid_ref: str = Field(min_length=1, max_length=500)
    item_codes: list[str] = Field(max_length=100)

    def review_values(self):
        from app.services.sick_leave_pay import SickLeavePayConfigError
        if not self.paid_ref.strip():
            raise SickLeavePayConfigError('请填写原工资已计入金额的核对依据。')
        return dict(day=self.date.isoformat(), attendance_ref=self.attendance_ref, duration_mode=self.duration_mode,
            duration_days=str(self.duration_days.normalize()) if self.duration_days is not None else None,
            duration_ref=(self.duration_ref or '').strip() or None, already_paid=format(self.already_paid, '.2f'),
            paid_ref=self.paid_ref.strip(), source_item_codes=self.item_codes)


class SickLeaveReviewRequest(BaseModel):
    quote_ref: str = Field(pattern=r'^[0-9a-f]{64}$')
    expected_version_id: int | None = Field(gt=0, strict=True)
    days: list[SickLeaveReviewDayRequest] = Field(min_length=1, max_length=1000)


# ---------- 方案与薪资项 ----------
@router.get("/payroll/schemes", response_model=list[dict])
async def list_schemes(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")
    rows = (await db.execute(
        select(SalaryScheme, WorkCalendar.name)
        .outerjoin(WorkCalendar, WorkCalendar.id == SalaryScheme.work_calendar_id)
        .order_by(SalaryScheme.code, SalaryScheme.version)
    )).all()
    return payroll_management_view([
        {
            "id": s.id, "code": s.code, "name": s.name, "version": s.version,
            "status": s.status,
            "effective_from": s.effective_from.isoformat(),
            "description": s.description,
            "day_count_mode": s.day_count_mode,
            "work_calendar_id": s.work_calendar_id,
            "work_calendar_name": calendar_name,
        }
        for s, calendar_name in rows
    ], principal)


@router.get("/payroll/scheme-work-calendars", response_model=list[dict])
async def scheme_work_calendars(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')
    rows = (await db.execute(
        select(WorkCalendar.id, WorkCalendar.name).order_by(WorkCalendar.name, WorkCalendar.id)
    )).all()
    return [{"id": row.id, "name": row.name} for row in rows]


@router.get("/payroll/schemes/{scheme_id}/items", response_model=list[dict])
async def list_scheme_items(
    scheme_id: int, db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    """薪资项列表。前端公式编辑器用它展示可用变量与校验结果。"""
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")
    rows = (
        await db.execute(
            select(SalaryItem)
            .where(SalaryItem.scheme_id == scheme_id)
            .order_by(SalaryItem.calc_order, SalaryItem.code)
        )
    ).scalars().all()
    return payroll_management_view([
        {
            "id": i.id, "code": i.code, "name": i.name, "formula": i.formula,
            "item_type": i.item_type, "calc_order": i.calc_order,
            "taxable": i.taxable, "allow_negative": i.allow_negative,
        }
        for i in rows
    ], principal)


@router.post("/payroll/schemes/{scheme_id}/validate", response_model=dict)
async def validate_scheme(
    scheme_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """发布前静态校验（不发布，只报告）。

    返回每一条薪资项的校验结论与具体问题，
    让 HR 知道该改哪一条、改成什么。
    """
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    rows = (
        await db.execute(
            select(SalaryItem).where(SalaryItem.scheme_id == scheme_id)
        )
    ).scalars().all()
    if not rows:
        raise NotFound("该方案尚未配置薪资项")

    items = [
        CalcItem(
            code=r.code, name=r.name, formula=r.formula,
            item_type=r.item_type, calc_order=r.calc_order,
            taxable=r.taxable, allow_negative=r.allow_negative,
        )
        for r in rows
    ]

    # 整体校验一次。循环依赖是全局问题，逐项校验看不出来。
    try:
        order = validate_graph(items)
    except PayrollRuleError as e:
        return {
            "valid": False,
            "message": "校验未通过，请修正后发布",
            "problems": [{"code": "-", "name": "整体依赖", "message": str(e)}],
        }

    # 整体通过后，再给每项的独立结论（便于前端逐条展示）
    problems = []
    for it in items:
        try:
            validate_fields(it, {i.code for i in items})
        except PayrollRuleError as e:
            problems.append({"code": it.code, "name": it.name, "message": str(e)})

    if problems:
        return {
            "valid": False,
            "message": f"发现 {len(problems)} 处问题，请修正后发布",
            "problems": problems,
        }

    return {
        "valid": True,
        "message": f"校验通过，共 {len(items)} 个薪资项",
        "calc_order": [i.code for i in order],
        "items": [
            {"code": i.code, "name": i.name, "formula": i.formula,
             "item_type": i.item_type, "calc_order": i.calc_order}
            for i in items
        ],
    }




@router.post("/payroll/schemes/{scheme_id}/publish", response_model=dict)
async def publish_scheme(
    scheme_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """发布方案（draft → published）。

    发布前**强制**整体校验通过——带病的公式不允许参与算薪。
    幂等：已发布的方案重复发布返回成功但不做修改。
    """
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    scheme = await db.get(SalaryScheme, scheme_id)
    if scheme is None:
        raise NotFound("薪资方案不存在")

    if scheme.status == "published":
        await _recheck_payroll_management_write(request, db, principal)
        return {
            "scheme_id": scheme.id, "status": scheme.status,
            "message": "该方案此前已发布，本次未做修改。",
            "idempotent": True,
        }

    rows = (
        await db.execute(
            select(SalaryItem).where(SalaryItem.scheme_id == scheme_id)
        )
    ).scalars().all()
    if not rows:
        raise NotFound("该方案尚未配置薪资项，请先添加至少一个薪资项再发布")

    items = [
        CalcItem(
            code=r.code, name=r.name, formula=r.formula,
            item_type=r.item_type, calc_order=r.calc_order,
            taxable=r.taxable, allow_negative=r.allow_negative,
        )
        for r in rows
    ]
    problems: list[dict] = []
    try:
        validate_graph(items)
    except PayrollRuleError as e:
        problems.append({"code": "-", "name": "整体依赖", "message": str(e)})
    else:
        for it in items:
            try:
                validate_fields(it, {i.code for i in items})
            except PayrollRuleError as e:
                problems.append({"code": it.code, "name": it.name, "message": str(e)})
    if problems:
        detail = "；".join(
            f"{p['name']}({p['code']})：{p['message']}" for p in problems
        )
        raise NotFound(
            f"校验未通过，共 {len(problems)} 处问题，修正后才能发布：{detail}"
        )

    scheme.status = "published"
    await _recheck_payroll_management_write(request, db, principal)
    await db.commit()
    return {
        "scheme_id": scheme.id, "status": scheme.status,
        "message": f"方案「{scheme.name}」已发布，可以开始算薪。",
        "idempotent": False,
    }


@router.post("/payroll/schemes/{scheme_id}/unpublish", response_model=dict)
async def unpublish_scheme(
    scheme_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """取消发布（published → draft）—— W12 用户反馈②。

    历史方案需要修改时先取消发布回到草稿态。守卫：
    - 已锁定（locked）的算薪任务说明该方案已产生正式工资，不能撤回
    - 仅 calculated/draft 任务时允许撤回，草稿任务随之保留但不再可用
    """
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    scheme = await db.get(SalaryScheme, scheme_id)
    if scheme is None:
        raise NotFound("薪资方案不存在")
    if scheme.status != "published":
        raise NotFound("只有「已发布」的方案才能取消发布")

    locked_tasks = (await db.execute(
        select(func.count(PayrollTask.id)).where(
            PayrollTask.scheme_id == scheme.id,
            PayrollTask.status == TASK_LOCKED,
        )
    )).scalar_one()
    if locked_tasks:
        raise NotFound(
            f"该方案有 {locked_tasks} 个已锁定的算薪任务（正式工资已定稿），"
            f"不能取消发布。如需调整请新建方案。"
        )

    scheme.status = "draft"
    await _recheck_payroll_management_write(request, db, principal)
    await db.commit()
    return {
        "scheme_id": scheme.id, "status": scheme.status,
        "message": f"方案「{scheme.name}」已取消发布，回到草稿态，可修改薪资项后重新发布。",
    }


class SchemeCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    version: str = Field(default="v1", max_length=16)
    effective_from: date
    description: str | None = Field(default=None, max_length=500)
    day_count_mode: Literal["fixed_21_75", "calendar_days", "workdays", "scheduled_days"] = "fixed_21_75"
    work_calendar_id: int | None = Field(default=None, gt=0)


class SalaryItemCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    formula: str = Field(min_length=1, max_length=2000)
    item_type: str = Field(
        default="income", pattern="^(income|deduction|statistical|tax)$"
    )
    calc_order: int = Field(default=0, ge=0, le=9999)
    taxable: bool = True
    allow_negative: bool = False


@router.post("/payroll/schemes", status_code=201)
async def create_scheme(
    payload: SchemeCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """新建薪资方案（草稿状态，需校验通过后发布）。"""
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    calendar_name = None
    if payload.day_count_mode == "workdays":
        from app.api.auth import ApiError
        if payload.work_calendar_id is None:
            raise ApiError("PAYROLL_WORK_CALENDAR_REQUIRED", "选工作日天数时，请为这个薪资方案选择一份工作日历。", 422)
        calendar_name = await db.scalar(
            select(WorkCalendar.name).where(WorkCalendar.id == payload.work_calendar_id).with_for_update(key_share=True, read=True)
        )
        if calendar_name is None:
            raise ApiError("PAYROLL_WORK_CALENDAR_UNAVAILABLE", "这份工作日历已不可用，请重新选择。", 409)
    elif payload.work_calendar_id is not None:
        from app.api.auth import ApiError
        raise ApiError("PAYROLL_WORK_CALENDAR_REQUIRED", "只有选择工作日天数时才需要工作日历。", 422)

    exists = (
        await db.execute(
            select(SalaryScheme).where(
                SalaryScheme.code == payload.code,
                SalaryScheme.version == payload.version,
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"方案「{payload.code}」版本 {payload.version} 已存在")

    scheme = SalaryScheme(
        code=payload.code, name=payload.name, version=payload.version,
        status="draft", effective_from=payload.effective_from,
        description=payload.description,
        day_count_mode=payload.day_count_mode, work_calendar_id=payload.work_calendar_id,
    )
    db.add(scheme)
    await _recheck_payroll_management_write(request, db, principal)
    await db.commit()
    await db.refresh(scheme)
    return {
        "id": scheme.id, "code": scheme.code, "name": scheme.name,
        "status": scheme.status,
        "day_count_mode": scheme.day_count_mode, "work_calendar_id": scheme.work_calendar_id,
        "work_calendar_name": calendar_name,
        "message": "方案已创建（草稿）。配置薪资项并校验通过后即可发布。",
    }


@router.post("/payroll/schemes/{scheme_id}/items", status_code=201)
async def create_salary_item(
    scheme_id: int, payload: SalaryItemCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """新增薪资项。保存时即时校验语法与字段，避免攒一堆错误再改。"""
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    scheme = await db.get(SalaryScheme, scheme_id)
    if scheme is None:
        raise NotFound("薪资方案不存在")
    if scheme.status == "published":
        raise NotFound(
            "方案已发布，不能直接增删薪资项。请创建新版本进行修改，"
            "以免影响已锁定工资的解释依据。"
        )

    exists = (
        await db.execute(
            select(SalaryItem).where(
                SalaryItem.scheme_id == scheme_id, SalaryItem.code == payload.code
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"薪资项编码「{payload.code}」已存在")

    candidate = CalcItem(
        code=payload.code, name=payload.name, formula=payload.formula,
        item_type=payload.item_type, calc_order=payload.calc_order,
        taxable=payload.taxable, allow_negative=payload.allow_negative,
    )
    # 先判定"引用的薪资项是否尚未创建"——这是**正常的操作顺序问题**
    # （HR 可能想先建汇总项），必须明确告诉他先建哪个，
    # 而不是笼统报"引用了未知变量"。
    sibling_codes = {
        r.code
        for r in (
            await db.execute(
                select(SalaryItem).where(SalaryItem.scheme_id == scheme_id)
            )
        ).scalars().all()
    }
    not_yet = (
        collect_references(payload.formula)
        - sibling_codes
        - set(FIELD_SPECS.keys())
        - {payload.code}
    )
    if not_yet:
        raise NotFound(
            f"公式引用了尚未创建的薪资项：{sorted(not_yet)}。"
            f"请先创建这些薪资项，再创建本项（引用统一用编码，如 {sorted(not_yet)[0]}）。"
        )

    # 即时校验：语法错、字段拼错立即拦下，不让错误堆积
    try:
        validate_fields(candidate, sibling_codes)
    except PayrollRuleError as e:
        raise NotFound(f"公式有问题：{e}")

    row = SalaryItem(
        scheme_id=scheme_id, code=payload.code, name=payload.name,
        formula=payload.formula, item_type=payload.item_type,
        calc_order=payload.calc_order, taxable=payload.taxable,
        allow_negative=payload.allow_negative,
    )
    db.add(row)
    await _recheck_payroll_management_write(request, db, principal)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id, "code": row.code, "name": row.name,
        "formula": row.formula, "item_type": row.item_type,
        "message": "薪资项已添加。建议执行一次「校验」检查依赖关系与计算顺序。",
    }


# ---------- W11：薪资项维护（修改/删除） + 可视化变量目录 ----------

class SalaryItemUpdate(BaseModel):
    """薪资项修改。编码不可改（被公式引用的锚点），其余均可。"""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    formula: str | None = Field(default=None, min_length=1, max_length=2000)
    item_type: str | None = Field(
        default=None, pattern="^(income|deduction|statistical|tax)$"
    )
    calc_order: int | None = Field(default=None, ge=0, le=9999)
    taxable: bool | None = None
    allow_negative: bool | None = None


def _variable_catalog() -> list[dict]:
    """公式变量目录（W11）：按来源分组，前端点选插入。

    前缀约定（用户要求可视化名称）：
    - 考勤_  来自日考勤汇总（如 考勤_工作日加班分钟 = workday_ot_minutes）
    - 档案_  来自员工薪资档案
    - 社保_  社保公积金基数与金额
    - 口径_  系统口径参数
    - 派生_  系统按考勤/档案派生的金额
    """
    groups: dict[str, list[tuple[str, str]]] = {
        "考勤": [
            ("standard_days", "应出勤天数"), ("actual_days", "实出勤天数"),
            ("standard_minutes", "应出勤分钟"), ("actual_minutes", "实出勤分钟"),
            ("workday_ot_minutes", "工作日加班分钟"),
            ("restday_ot_minutes", "休息日加班分钟"),
            ("holiday_ot_minutes", "法定节假日加班分钟"),
            ("total_ot_minutes", "加班分钟合计"),
            ("late_minutes", "迟到分钟"), ("early_leave_minutes", "早退分钟"),
            ("leave_minutes", "请假分钟"), ("leave_days", "请假天数"),
            ("absent_days", "旷工天数"), ("absent_minutes", "已核定旷工分钟"),
            ("missing_punch_days", "缺卡天数"),
        ],
        "薪资档案": [
            ("base_salary", "基本工资（月薪）"), ("annual_salary", "年薪"),
            ("position_salary", "岗位工资"), ("meal_allowance", "餐补"),
            ("performance_bonus", "绩效奖金"),
        ],
        "计件资料": [
            ("piecework_pay", "已审核计件金额"),
        ],
        "病假工资": [
            ("sick_leave_adjustment", "病假工资差额"),
        ],
        "社保公积金": [
            ("si_employee", "社保个人合计"), ("hf_employee", "公积金个人合计"),
            ("si_employer", "社保单位合计"), ("hf_employer", "公积金单位合计"),
            ("si_base", "社保申报基数"), ("hf_base", "公积金申报基数"),
        ],
        "口径参数": [
            ("standard_workdays", "月工作日"), ("daily_work_hours", "每日标准工时"),
            ("monthly_salary_days", "月计薪天数"),
            ("workday_ot_rate", "工作日加班倍率"),
            ("restday_ot_rate", "休息日加班倍率"),
            ("holiday_ot_rate", "法定节假日加班倍率"),
            ("employed_days", "当月在册天数"), ("calendar_days", "当月自然天数"),
        ],
        "派生金额": [
            ("daily_rate", "日薪"), ("hourly_rate", "时薪"),
            ("workday_ot_pay", "工作日加班费"), ("restday_ot_pay", "休息日加班费"),
            ("holiday_ot_pay", "法定节假日加班费"), ("total_ot_pay", "加班费合计"),
            ("attendance_factor", "出勤折算系数"),
        ],
    }
    groups['年度发放']=[('annual_payment','年度集中发放金额'),('annual_prior_repayment','以前待扣款本期扣回'),('annual_overpayment_repayment','年度多发款本期扣回'),('annual_recovery_refund','年度多收款本期退还'),('annual_monthly_basis','年度方案日常计薪月基数')]
    out: list[dict] = []
    for group, pairs in groups.items():
        out.append({
            "group": group,
            "items": [
                {
                    "code": code,
                    # 用户要求：前端显示「考勤_工作日加班分钟」这类带来源前缀的名称
                    "label": f"{group}_{label}",
                    "name": FIELD_SPECS.get(code, label),
                }
                for code, label in pairs
            ],
        })
    return out


@router.get("/payroll/variable-catalog", response_model=list[dict])
async def variable_catalog(principal: CurrentPrincipal) -> list[dict]:
    """公式变量目录（按来源分组，前端可视化点选）。"""
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")
    return _variable_catalog()


@router.put("/payroll/schemes/{scheme_id}/items/{item_id}", response_model=dict)
async def update_salary_item(
    scheme_id: int, item_id: int, payload: SalaryItemUpdate,
    request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """修改薪资项（仅草稿方案）。保存时重新校验公式。"""
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    scheme = await db.get(SalaryScheme, scheme_id)
    if scheme is None:
        raise NotFound("薪资方案不存在")
    if scheme.status == "published":
        raise NotFound("方案已发布，不能修改薪资项。请创建新版本进行修改。")

    row = await db.get(SalaryItem, item_id)
    if row is None or row.scheme_id != scheme_id:
        raise NotFound("薪资项不存在")

    if payload.formula is not None:
        row.formula = payload.formula
    if payload.name is not None:
        row.name = payload.name
    if payload.item_type is not None:
        row.item_type = payload.item_type
    if payload.calc_order is not None:
        row.calc_order = payload.calc_order
    if payload.taxable is not None:
        row.taxable = payload.taxable
    if payload.allow_negative is not None:
        row.allow_negative = payload.allow_negative

    # 重新校验：引用别的薪资项 → 校验图；语法错 → 拒绝保存
    sibling_codes = {
        r.code
        for r in (
            await db.execute(
                select(SalaryItem).where(SalaryItem.scheme_id == scheme_id)
            )
        ).scalars().all()
    }
    candidate = CalcItem(
        code=row.code, name=row.name, formula=row.formula,
        item_type=row.item_type, calc_order=row.calc_order,
        taxable=row.taxable, allow_negative=row.allow_negative,
    )
    try:
        validate_fields(candidate, sibling_codes)
    except PayrollRuleError as e:
        await db.rollback()
        raise NotFound(f"公式有问题：{e}")

    await _recheck_payroll_management_write(request, db, principal)
    await db.commit()
    return {
        "id": row.id, "code": row.code, "name": row.name,
        "formula": row.formula, "item_type": row.item_type,
        "message": "薪资项已保存。",
    }


@router.delete("/payroll/schemes/{scheme_id}/items/{item_id}", response_model=dict)
async def delete_salary_item(
    scheme_id: int, item_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """删除薪资项（仅草稿方案）。被其他公式引用时拒绝并指出引用方。"""
    if not principal.has_permission("payroll:write"):
        raise Forbidden("payroll:write")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    scheme = await db.get(SalaryScheme, scheme_id)
    if scheme is None:
        raise NotFound("薪资方案不存在")
    if scheme.status == "published":
        raise NotFound("方案已发布，不能删除薪资项。请创建新版本进行修改。")

    row = await db.get(SalaryItem, item_id)
    if row is None or row.scheme_id != scheme_id:
        raise NotFound("薪资项不存在")

    # 引用检查：别的薪资项公式里引用了本项编码 → 拒绝删除
    siblings = (
        await db.execute(
            select(SalaryItem).where(
                SalaryItem.scheme_id == scheme_id, SalaryItem.id != item_id
            )
        )
    ).scalars().all()
    referencing = [
        s.name for s in siblings if row.code in collect_references(s.formula)
    ]
    if referencing:
        raise NotFound(
            f"薪资项「{row.name}」被以下薪资项的公式引用，无法删除："
            f"{'、'.join(referencing)}。请先修改引用方的公式。"
        )

    await db.delete(row)
    await _recheck_payroll_management_write(request, db, principal)
    await db.commit()
    return {"message": f"薪资项「{row.name}」已删除。"}


# ---------- 试算 ----------
@router.post("/payroll/calculate", response_model=dict)
async def calculate(
    payload: CalculateRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """试算（可重复执行，结果幂等）。

    试算**不写个税台账**——台账只在锁定时累加（P3/P4）。
    重复执行会覆盖草稿工资单，但金额稳定不变。
    """
    return await _calculate_payroll(payload, request, db, principal)


async def _calculate_payroll(payload, request, db, principal, *, reopen_original=None, sick_context=None):
    if not principal.has_permission("payroll:calculate"):
        raise Forbidden("payroll:calculate")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    try:
        start, end = period_bounds(payload.period)
    except (ValueError, ArithmeticError):
        raise NotFound("工资期间无效，请按年月重新选择")
    access = await employee_access(db, principal)
    target_stmt = select(Employee)
    if payload.employee_ids is not None:
        if not payload.employee_ids:
            raise NotFound("请选择需要试算的员工")
        await access.require_ids(db, payload.employee_ids, "员工不存在或无权处理本次试算")
        target_stmt = target_stmt.where(Employee.id.in_(payload.employee_ids))
    candidates = (await db.execute(target_stmt)).scalars().all()
    await access.require_ids(db, [e.id for e in candidates], "员工不存在或无权处理本次试算")
    uncertain = [e.employee_no for e in candidates if not e.hire_date or (e.status == "left" and not e.leave_date)]
    if uncertain:
        raise NotFound(f"以下员工的任职日期不完整，请先补齐入职、离职日期再试算：{uncertain}")
    try:
        from app.models.payroll_attendance_period import PayrollAttendancePeriod
        selected = (await db.scalars(select(PayrollAttendancePeriod).where(
            PayrollAttendancePeriod.active, PayrollAttendancePeriod.pay_month == payload.period,
            PayrollAttendancePeriod.employee_id.in_([e.id for e in candidates]),
        ))).all()
        dates = {record.employee_id: (record.start_date, record.end_date) for record in selected}
        employees = []
        for employee in candidates:
            hire = employment_day(employee.hire_date)
            pay_end = last_pay_day(employee)
            first, last = dates.get(employee.id, (start, end))
            if hire <= last and (pay_end is None or pay_end >= first):
                employees.append(employee)
            else:
                await ensure_payroll_sources(db, employee, start, end, attendance_dates=(first, last))
    except ValueError as exc:
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_EMPLOYMENT_REVIEW_REQUIRED',str(exc),409) from None
    if payload.employee_ids is not None and len(employees) != len(candidates):
        raise NotFound("所选员工的任职日期与工资期间不符，本次未覆盖工资，请核对员工和月份")
    await access.require_ids(db, [e.id for e in employees], "员工不存在或无权处理本次试算")
    if not employees:
        raise NotFound("所选工资期间没有符合任职日期的员工，无法试算")

    scheme = await db.get(SalaryScheme, payload.scheme_id)
    if scheme is None:
        raise NotFound("薪资方案不存在")
    if scheme.status != "published":
        raise NotFound(
            f"方案「{scheme.name}」当前为{scheme.status}，只有「已发布」的方案才能算薪"
        )
    if scheme.effective_from > end:
        raise NotFound(f"方案「{scheme.name}」在所选工资期间尚未生效，请核对方案和月份")

    item_rows = (
        await db.execute(
            select(SalaryItem)
            .where(SalaryItem.scheme_id == scheme.id)
            .order_by(SalaryItem.calc_order, SalaryItem.code)
        )
    ).scalars().all()
    if not item_rows:
        raise NotFound("该方案尚未配置薪资项，无法算薪")

    calc_items = [
        CalcItem(
            code=r.code, name=r.name, formula=r.formula,
            item_type=r.item_type, calc_order=r.calc_order,
            taxable=r.taxable, allow_negative=r.allow_negative,
        )
        for r in item_rows
    ]
    try:
        validate_graph(calc_items)
    except PayrollRuleError as e:
        raise NotFound(f"薪资项配置有误，无法算薪：{e}")

    # 方案同月的主批和补算批共用试算闸门，校验重叠和保存处于同一事务。
    key = idempotency_key(scheme.id, payload.period, "v1")
    from app.services.attendance_freshness import lock_payroll_key, lock_employees
    from app.services.payroll_employment import checked_snapshot
    from app.services.payroll_month_start import (
        employees_with_previous_payroll_reopen, record_payroll_month_starts,
    )
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await lock_payroll_key(db, key)
    employees = await lock_employees(db, [e.id for e in employees],no_key=True)
    from app.core.login_access import current_login
    if principal.session_version is not None:
        await current_login(request,db,lock=True)
    access=await employee_access(db,principal)
    await access.require_ids(db,[e.id for e in employees])
    try:
        windows = await attendance_windows(db, [e.id for e in employees], payload.period)
        if not access.unrestricted and await has_split_windows(db, windows):
            raise NotFound('借调月份的整单由负责全公司的薪资专员办理，请从借调分段查看本部门。')
        for employee in employees:
            window = windows[employee.id]
            if employment_context(employee, window.start, window.end)['employed_days'] == 0:
                raise ValueError('员工的任职日期或考勤周期已变化，请重新选定本次工资的员工范围。')
            await ensure_payroll_sources(db, employee, start, end, items=calc_items,
                                         attendance_dates=(window.start, window.end))
    except ValueError as exc:
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_EMPLOYMENT_REVIEW_REQUIRED',str(exc),409) from None

    employee_ids = set(windows)
    pending_reopen = await employees_with_previous_payroll_reopen(
        db, start, employee_ids, review_status='pending_review',
    )
    if pending_reopen:
        from app.api.auth import ApiError

        employee_nos = '、'.join(employee.employee_no for employee in employees if employee.id in pending_reopen)
        raise ApiError(
            'PAYROLL_PREVIOUS_REOPEN_PENDING',
            f'工号为 {employee_nos} 的员工上月工资正在办理重开。请在修订完成或取消后重新试算。'
            '本次所选员工均未保存试算，可缩小员工范围先试算其他员工。',
            409,
        )

    if reopen_original is None:
        task = await db.scalar(select(PayrollTask).where(PayrollTask.idempotency_key == key))
        existing_details = await _trial_detail_ids(db, task)
        task_key = key
        if existing_details.keys() != employee_ids:
            stable_scope = ','.join(str(employee_id) for employee_id in sorted(employee_ids))
            separate_key = f'{key}:reopen={sha256(stable_scope.encode()).hexdigest()}'
            separate_task = await db.scalar(select(PayrollTask).where(PayrollTask.idempotency_key == separate_key))
            if separate_task is not None:
                task, task_key = separate_task, separate_key
                existing_details = await _trial_detail_ids(db, task)
            elif existing_details and employee_ids == await employees_with_previous_payroll_reopen(
                db, start, employee_ids, review_status=('cancelled', 'locked'),
            ):
                task, task_key, existing_details = None, separate_key, {}

        if task is not None:
            await _accessible_task(db, principal, access, task.id)
            if task.status == TASK_LOCKED:
                raise NotFound(
                    f"{payload.period} 的工资已锁定，不能重新试算覆盖。"
                    f"如需修正请使用调整单追加补发或冲回。"
                )
            if task.status not in (TASK_DRAFT, TASK_CALCULATED):
                raise NotFound('该任务已作废，不能重新试算')
            if existing_details and existing_details.keys() != employee_ids:
                raise NotFound('该任务已有不同的员工范围，请按原范围重新试算，本次未覆盖工资')

        if task_key != key or not existing_details:
            overlap = select(PayrollDetail.id).join(PayrollTask, PayrollTask.id == PayrollDetail.task_id).where(
                PayrollTask.scheme_id == scheme.id,
                PayrollTask.period == payload.period,
                PayrollTask.status.in_((TASK_DRAFT, TASK_CALCULATED, TASK_LOCKED)),
                PayrollDetail.employee_id.in_(employee_ids),
            )
            if task_key == key:
                # 主批首次创建时，也须避开仍存在的同方案补算明细。
                overlap = overlap.where(PayrollTask.idempotency_key.startswith(f'{key}:reopen='))
            elif task is not None:
                overlap = overlap.where(PayrollTask.id != task.id)
            if await db.scalar(overlap.limit(1)) is not None:
                from app.api.auth import ApiError

                raise ApiError(
                    'PAYROLL_TRIAL_SCOPE_OVERLAP',
                    '所选员工中有人已在本方案本月的其他批次试算。请按原范围重试，或缩小员工范围。'
                    '本次试算未保存。',
                    409,
                )

        reused = task is not None
        if task is None:
            task = PayrollTask(
                period=payload.period, scheme_id=scheme.id, status=TASK_DRAFT,
                rule_version="v1", idempotency_key=task_key, created_by=principal.employee_id,
            )
            db.add(task)
            await db.flush()
    else:
        existing_details = {}
    # 取薪资档案（年薪逐人配置）
    profiles = (
        await db.execute(
            select(SalaryProfile).where(
                SalaryProfile.employee_id.in_([e.id for e in employees]),
                SalaryProfile.status == "active",
                SalaryProfile.effective_from <= max(end, max(window.end for window in windows.values())),
            )
        )
    ).scalars().all()
    profile_map: dict[int, SalaryProfile] = {}
    histories: dict[int, list[SalaryProfile]] = {}
    pay_cutoffs = {employee.id: min(last_pay_day(employee) or end, end) for employee in employees}
    for p in profiles:
        histories.setdefault(p.employee_id, []).append(p)
        if p.effective_from > pay_cutoffs[p.employee_id]:
            continue
        # 取生效日期最新的一条
        cur = profile_map.get(p.employee_id)
        if cur is None or (p.effective_from, p.id) > (cur.effective_from, cur.id):
            profile_map[p.employee_id] = p

    missing_profile = [e.employee_no for e in employees if e.id not in profile_map]
    if missing_profile:
        raise NotFound(
            f"以下员工尚未配置薪资档案，无法算薪：{missing_profile}。"
            f"请先在「人事档案」中补齐。"
        )

    # 同一工资月可涵盖不同员工各自的考勤日期。
    ranges = {}
    for employee_id, window in windows.items():
        ranges.setdefault((window.start, window.end), []).append(employee_id)
    selected_ranges = [
        and_(DailyAttendance.employee_id.in_(ids), DailyAttendance.work_date.between(first, last))
        for (first, last), ids in ranges.items()
    ]
    attendance_rows = (await db.scalars(select(DailyAttendance).where(or_(*selected_ranges)))).all()
    att_map = {e.id: [] for e in employees}
    for row in attendance_rows:
        att_map[row.employee_id].append(row)
    for employee in employees:
        att_map[employee.id] = payroll_attendance_rows(employee, att_map[employee.id])

    # 先校验全员考勤齐全，再写任何草稿——
    # 避免"算了一半才发现有人缺考勤"的半成品状态。
    missing_attendance = [
        e.employee_no
        for e in employees
        if not (explicit_pay_end(e) and employment_context(e,windows[e.id].start,windows[e.id].end)['work_calendar_days'] == 0)
        and not any(int(r.standard_minutes or 0)>0 for r in att_map.get(e.id, []))
    ]
    if missing_attendance:
        raise NotFound(
            f"以下员工在本次考勤期间没有考勤汇总记录，无法算薪：{missing_attendance}。"
            f"请先在「考勤工作台」执行重算，再回来算薪。"
            f"（若本次考勤期间确实无排班，请先配置班次或导入考勤数据。）"
        )

    attendance_snapshots = {emp.id: await checked_snapshot(db, emp.id, windows[emp.id].start, windows[emp.id].end) for emp in employees}
    from app.services import daily_timezone_leaves
    from app.services.sick_leave_pay import SickLeavePayConfigError
    from app.services.sick_leave_payroll_flow import difference, load_unsettled_attendance, original_reference, prepare_basis
    leave_sources = await daily_timezone_leaves.load(db, list(windows), min(w.start for w in windows.values()),
                                                    max(w.end for w in windows.values()))
    from app.services.payroll_overtime_compensation import check_records as check_overtime_records
    try:
        await check_overtime_records(db, [row for employee in employees for row in att_map[employee.id]])
    except PayrollBasisError as exc:
        raise NotFound(str(exc)) from exc


    from app.services.payroll_calc import piecework_item
    from app.services.piecework import approved_basis, PieceworkError
    piecework_bases = {}
    if piecework_item(calc_items) is not None:
        try:
            for emp in employees:
                piecework_bases[emp.id] = await approved_basis(db, emp.id, payload.period, employee=emp, window=windows[emp.id])
        except PieceworkError as exc:
            await db.rollback()
            from app.api.auth import ApiError
            if reopen_original is not None:
                raise ApiError('PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW',
                    '无法核对原工资的计件资料。请先核对审核记录，补录或更正计件工资请办工资调整。', 409) from None
            raise ApiError('PAYROLL_PIECEWORK_REVIEW_REQUIRED', str(exc), status=409) from None

    # 社保与公积金分别按工资所属月份办理，全员资料齐全后才保存试算。
    try:
        contributions = await monthly_contributions(db, [employee.id for employee in employees], end)
    except InsuranceConfigError as exc:
        raise NotFound(str(exc)) from exc

    from app.services.annual_payroll import context as annual_context,fields_for,perform as annual_perform
    try:
        annual_contexts={emp.id:await annual_context(db,emp,payload.period,calc_items,reopening=reopen_original) for emp in employees}
    except AnnualPaymentError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_ANNUAL_REVIEW_REQUIRED',str(exc),409) from None

    from app.services.payroll_calc import comprehensive_hours_item
    from app.services.comprehensive_hours_payroll import basis as hours_basis, pending as pending_hours, verify_amount
    hours_item = comprehensive_hours_item(calc_items)
    try:
        hours_proofs = {employee.id: hours_basis(await pending_hours(db, employee.id, payload.period), hours_item)
                        for employee in employees}
        if reopen_original is not None:
            from app.services.comprehensive_hours_payroll import reopen_basis, REOPEN_REVIEW
            if hours_proofs[reopen_original.employee_id] is not None:
                raise PayrollRuleError(REOPEN_REVIEW)
            hours_proofs[reopen_original.employee_id] = await reopen_basis(db, reopen_original, hours_item)
    except PayrollRuleError as exc:
        if reopen_original is not None:
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW', str(exc), 409) from None
        raise NotFound(str(exc)) from exc

    # 试算结果用 UPSERT 覆盖草稿（幂等）
    total_net = Decimal("0")
    total_tax = Decimal("0")
    computed = 0
    sick_leave_pending_count = 0
    sick_leave_already_accounted_count = 0
    calendar_cache = {}

    for emp in employees:
        prof = profile_map[emp.id]
        try:
            agg = aggregate_attendance(att_map.get(emp.id, []))
        except PayrollBasisError as exc:
            raise NotFound(f'员工「{emp.name}」的考勤依据待核对：{exc}') from None

        window = windows[emp.id]
        try:
            day_count_basis = await resolve_day_count(
                db, scheme=scheme, employee=emp, start=window.start, end=window.end,
                calendar_cache=calendar_cache,
            )
        except PayrollBasisError as exc:
            message = f'员工「{emp.name}」：{exc}'
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_DAY_COUNT_REVIEW_REQUIRED', message, 409) from None
        day_count = Decimal(day_count_basis['days'])
        fields = period_fields(prof, agg, payload.period, emp, window, day_count=day_count)
        comprehensive_hours_basis = hours_proofs[emp.id]
        fields['comprehensive_overtime_minutes'] = Decimal(comprehensive_hours_basis['salary_minutes']) if comprehensive_hours_basis else Decimal(0)
        piecework_basis = piecework_bases.get(emp.id)
        fields['piecework_pay'] = Decimal(piecework_basis['amount']) if piecework_basis else Decimal(0)

        contribution = contributions[emp.id]
        contribution_fields = payroll_amounts(contribution)
        fields.update(contribution_fields)
        annual_ctx=annual_contexts[emp.id]
        from app.services.payroll_rate_segments import apply_segments, check_formula_rates, disputed_basis, salary_basis, used_overtime_rates
        try:
            rate_basis = salary_basis(emp, histories[emp.id], att_map[emp.id], window.start, window.end,
                                      pay_month=payload.period if window.basis is not None else None,
                                      day_count_basis=day_count_basis)
            check_formula_rates(emp, used_overtime_rates(rate_basis), calc_items)
            if await disputed_basis(db,emp.id,rate_basis):
                raise PayrollBasisError('本期采用的月薪与已核对的合同金额不一致，请先核对合同和薪资档案。')
            fields = apply_segments(fields_for(fields,annual_ctx), rate_basis, explicit_period=window.basis is not None)
        except PayrollBasisError as exc:
            raise NotFound(str(exc)) from exc

        sick_basis = None
        assessed = None
        try:
            sick_attendance = await load_unsettled_attendance(db, employee_id=emp.id,
                start=window.start, end=window.end, source=leave_sources,
                replacing_id=reopen_original.id if reopen_original is not None else None)
            if sick_attendance.basis.get('covered_by_locked_payroll'):
                sick_leave_already_accounted_count += 1
            if reopen_original is not None:
                from app.services.payroll_reopen_sick_leave import assess
                if sick_context is None:
                    raise SickLeavePayConfigError('请核对重开记录和年度款后再办理。')
                assessed = await assess(db, sick_context, reopen_original, sick_attendance,
                                        scheme.id, day_count_basis, calc_items, fields)
                if sick_context.quote_only:
                    return assessed
                if assessed:
                    fields['sick_leave_adjustment'] = difference(assessed['basis'])
            elif sick_attendance.days:
                before = run_payroll(calc_items, fields, tax=None, allow_intermediate_negative_net=annual_ctx is not None)
                sick_basis = await prepare_basis(db, employee_id=emp.id, scheme_id=scheme.id, period=payload.period,
                    detail_id=existing_details.get(emp.id), attendance=sick_attendance, day_count=day_count_basis,
                    items=calc_items, original=original_reference(before, fields))
                fields['sick_leave_adjustment'] = difference(sick_basis)
                if sick_basis['status'] == 'pending':
                    sick_leave_pending_count += 1
        except (SickLeavePayConfigError, PayrollRuleError, PayrollBasisError) as exc:
            message = f'员工「{emp.name}」：{exc}'
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', message, 409) from None

        from app.services.payroll_tax_settlement import calculate as calculate_tax, TaxSettlementError
        try:
            from app.services.absence_payroll import prepare as prepare_absence, apply_taxable
            restored_attendance=replace(agg,actual_minutes=agg.actual_minutes+agg.absent_minutes,
                fixed_salary=agg.fixed_salary.restored('absence') if agg.fixed_salary is not None else None,
                absent_minutes=0,absent_days=Decimal(agg.absent_days)-agg.confirmed_absent_days,
                confirmed_absent_days=Decimal(0))
            restored_fields = period_fields(prof, restored_attendance, payload.period, emp, window, day_count=day_count)
            restored_fields.update(contribution_fields)
            restored_fields['piecework_pay'] = fields['piecework_pay']
            restored_fields['comprehensive_overtime_minutes'] = fields['comprehensive_overtime_minutes']
            restored_fields['sick_leave_adjustment'] = fields['sick_leave_adjustment']
            restored_fields=apply_segments(fields_for(restored_fields,annual_ctx), rate_basis, explicit_period=window.basis is not None, attendance_restoration='absence')
            annual_normal = None
            annual_basis=None
            if annual_ctx is not None:
                extra=max(0,agg.absent_minutes+agg.leave_minutes+agg.late_minutes+agg.early_leave_minutes)
                normal_attendance=replace(agg,actual_minutes=min(agg.standard_minutes,agg.actual_minutes+extra),
                    fixed_salary=agg.fixed_salary.restored('all') if agg.fixed_salary is not None else None,
                    absent_minutes=0,absent_days=Decimal(0),confirmed_absent_days=Decimal(0),leave_minutes=0,late_minutes=0,early_leave_minutes=0)
                normal_fields = period_fields(prof, normal_attendance, payload.period, emp, window, day_count=day_count)
                normal_fields.update(contribution_fields)
                normal_fields['piecework_pay']=fields['piecework_pay']
                normal_fields['comprehensive_overtime_minutes'] = fields['comprehensive_overtime_minutes']
                normal_fields['sick_leave_adjustment'] = fields['sick_leave_adjustment']
                annual_normal = apply_segments(fields_for(normal_fields,annual_ctx),rate_basis,
                    explicit_period=window.basis is not None,attendance_restoration='normal')
            if reopen_original is not None:
                from app.services.payroll_reopen_regular_trial import RegularTrialError, trial_regular_payroll_reopen
                try:
                    result = await trial_regular_payroll_reopen(db, original_detail_id=reopen_original.id,
                        employee_id=emp.id, period=payload.period, items=calc_items, fields=fields,
                        attendance_snapshot=attendance_snapshots[emp.id], restored_fields=restored_fields,
                        annual_context=annual_ctx, approved_piecework=piecework_basis,
                        confirmed_hours=comprehensive_hours_basis, sick_review=assessed, annual_normal=annual_normal)
                except RegularTrialError as exc:
                    from app.api.auth import ApiError
                    raise ApiError('PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW', str(exc), 409) from None
                result.calculation_basis['scheme_version'] = scheme.version
                result.draft.insurance_basis = contribution_snapshot(payload.period, contribution)
                result.draft.attendance_period_basis = window.basis
                result.draft.salary_rate_basis = rate_basis
                return result
            if annual_ctx is not None:
                summary,annual_basis,absence_basis,tax_snapshot=await annual_perform(db,emp,payload.period,calc_items,
                    fields,restored_fields,annual_normal,attendance_snapshots[emp.id],annual_ctx)
            else:
                absence_basis=prepare_absence(calc_items,fields,restored_fields,attendance_snapshots[emp.id])
                summary = run_payroll(calc_items, fields, tax=None)
                summary = apply_taxable(summary,absence_basis)
                month_tax, tax_snapshot = await calculate_tax(db, emp, payload.period, summary,absence_basis=absence_basis)
                summary = run_payroll(calc_items, fields, tax=month_tax)
                summary = apply_taxable(summary,absence_basis)
            verify_amount(summary, comprehensive_hours_basis)
            if sick_basis and sick_basis['status'] == 'applied' and (summary.net_pay < 0 or summary.gross_pay < 0):
                raise PayrollRuleError('病假工资扣减后金额为负，请先核对原工资和病假差额。')
        except (PayrollRuleError, TaxSettlementError, AnnualPaymentError) as e:
            error_message=f"员工「{emp.name}」算薪失败：{e}"
            await db.rollback()
            if isinstance(e,AnnualPaymentError):
                from app.api.auth import ApiError
                raise ApiError('PAYROLL_ANNUAL_REVIEW_REQUIRED',error_message,409) from None
            raise NotFound(error_message)

        stmt_detail = pg_insert(PayrollDetail).values(
            task_id=task.id, employee_id=emp.id, period=payload.period, revision_no=1,
            insurance_basis=contribution_snapshot(payload.period, contribution),
            attendance_period_basis=window.basis, salary_rate_basis=rate_basis, attendance_snapshot=attendance_snapshots[emp.id], tax_snapshot=tax_snapshot,
            absence_payroll_basis=absence_basis,
            sick_leave_pay_basis=sick_basis,
            piecework_payroll_basis=piecework_basis, comprehensive_hours_basis=comprehensive_hours_basis,
            annual_payroll_basis=annual_basis,
            gross_pay=summary.gross_pay, si_employee=summary.si_employee,
            hf_employee=summary.hf_employee, taxable_income=summary.taxable_income,
            tax=summary.tax, net_pay=summary.net_pay, status="draft",
        )
        stmt_detail = stmt_detail.on_conflict_do_update(
            constraint="uq_payroll_detail_task_emp_revision",
            where=and_(PayrollDetail.status == "draft", current_payroll_detail()),
            set_={
                "insurance_basis": stmt_detail.excluded.insurance_basis,
                "attendance_period_basis": stmt_detail.excluded.attendance_period_basis,
                "salary_rate_basis": stmt_detail.excluded.salary_rate_basis,
                "attendance_snapshot": stmt_detail.excluded.attendance_snapshot,
                "absence_payroll_basis": stmt_detail.excluded.absence_payroll_basis,
                "sick_leave_pay_basis": stmt_detail.excluded.sick_leave_pay_basis,
                "piecework_payroll_basis": stmt_detail.excluded.piecework_payroll_basis,
                "comprehensive_hours_basis": stmt_detail.excluded.comprehensive_hours_basis,
                "annual_payroll_basis": stmt_detail.excluded.annual_payroll_basis,
                "tax_snapshot": stmt_detail.excluded.tax_snapshot,
                "gross_pay": stmt_detail.excluded.gross_pay,
                "si_employee": stmt_detail.excluded.si_employee,
                "hf_employee": stmt_detail.excluded.hf_employee,
                "taxable_income": stmt_detail.excluded.taxable_income,
                "tax": stmt_detail.excluded.tax,
                "net_pay": stmt_detail.excluded.net_pay,
            },
        )
        detail_id = await db.scalar(stmt_detail.returning(PayrollDetail.id))
        if detail_id is None:
            from app.api.auth import ApiError
            raise ApiError("PAYROLL_DRAFT_CHANGED", "当前工资明细已变化，请重新打开批次核对。", 409)

        # 明细项（可解释性载体）：每个薪资项的金额与所用公式都要落库。
        # 先删后插保证幂等——重复试算不会堆积重复明细。
        await db.execute(delete(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail_id))
        for it in summary.items:
            db.add(PayrollDetailItem(
                detail_id=detail_id,
                item_code=it.code, item_name=it.name,
                amount=it.amount, item_type=it.item_type,
                formula_used=it.formula, rule_version=task.rule_version,
            ))

        total_net += summary.net_pay
        total_tax += summary.tax
        computed += 1

    task.status = TASK_CALCULATED
    task.employee_count = computed
    task.total_net = total_net
    task.total_tax = total_tax
    task.rule_snapshot = json.dumps(
        {
            "scheme_code": scheme.code,
            "scheme_version": scheme.version,
            "items": [
                {"code": i.code, "name": i.name, "formula": i.formula,
                 "item_type": i.item_type}
                for i in calc_items
            ],
            "calculated_at": datetime_now_iso(),
        },
        ensure_ascii=False,
    )

    await record_payroll_month_starts(db, task.id)
    await db.commit()

    return {
        "task_id": task.id,
        "period": payload.period,
        "status": task.status,
        "employee_count": computed,
        "total_net": str(total_net),
        "total_tax": str(total_tax),
        "sick_leave_pending_count": sick_leave_pending_count,
        "sick_leave_already_accounted_count": sick_leave_already_accounted_count,
        "reused_task": reused,
        "message": (
            f"已为 {computed} 名员工完成 {payload.period} 试算。"
            + (f"有 {sick_leave_pending_count} 人的病假工资待核对，请打开工资明细核对后重新试算。"
               if sick_leave_pending_count else "可反复重新试算，结果不会重复累加；确认无误后再锁定。")
            + (f"有 {sick_leave_already_accounted_count} 人的病假时段已在其他锁定工资采用，本次只核对剩余时段。"
               if sick_leave_already_accounted_count else "")
        ),
    }


async def _accumulate_tax_ledger(db, task: PayrollTask, details: list) -> None:
    """锁定时按已经复核的个税依据更新累计，原任务重复锁定不进入这里。"""
    from app.services.payroll_tax_settlement import accumulate
    await accumulate(db, task, details)


def datetime_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- 锁定 ----------
@router.post("/payroll/tasks/{task_id}/lock", response_model=dict)
async def lock_task(
    task_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """锁定任务。

    **只改 status，绝不改金额**（P3）。
    重复锁定同一任务返回幂等成功——第二次不会重复累加个税台账。
    """
    if not principal.has_permission("payroll:lock"):
        raise Forbidden("payroll:lock")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    access = await employee_access(db, principal)
    task = await _accessible_task(db, principal, access, task_id)

    from app.services.attendance_freshness import lock_payroll_key, lock_employees
    from app.services.payroll_employment import detail_status
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await lock_payroll_key(db, task.idempotency_key)
    ids = list(await db.scalars(select(PayrollCurrentDetail.employee_id).where(PayrollCurrentDetail.task_id == task.id)))
    await lock_employees(db, ids,no_key=True)
    from app.core.login_access import current_login
    if principal.session_version is not None:
        await current_login(request,db,lock=True)
    access=await employee_access(db,principal)
    await _accessible_task(db,principal,access,task_id)
    await db.refresh(task)
    if task.status == TASK_LOCKED:
        return {
            "task_id": task.id,
            "status": task.status,
            "message": "该任务此前已锁定，本次操作未做任何修改。",
            "idempotent": True,
        }

    count = (
        await db.execute(
            select(func.count(PayrollCurrentDetail.detail_id)).where(PayrollCurrentDetail.task_id == task.id)
        )
    ).scalar_one()

    try:
        assert_can_lock(task.status, count)
    except PayrollStateError as e:
        raise NotFound(e.message)

    details = (
        await db.execute(select(PayrollDetail).where(PayrollDetail.task_id == task.id, current_payroll_detail()))
    ).scalars().all()

    scheme = await db.get(SalaryScheme, task.scheme_id, populate_existing=True)
    start,end = period_bounds(task.period)
    from app.services.piecework import validate_payroll_basis as validate_piecework, PieceworkError
    current_items = (await db.scalars(select(SalaryItem).where(SalaryItem.scheme_id == task.scheme_id)
                                     .execution_options(populate_existing=True))).all()
    piecework_items = [CalcItem(code=r.code, name=r.name, formula=r.formula, item_type=r.item_type,
        calc_order=r.calc_order, taxable=r.taxable, allow_negative=r.allow_negative) for r in current_items]
    try:
        windows = await attendance_windows(db, ids, task.period)
    except ValueError as exc:
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_ATTENDANCE_CHANGED', str(exc), status=409) from None
    from app.services import daily_timezone_leaves
    from app.services.sick_leave_pay import SickLeavePayConfigError
    from app.services.sick_leave_payroll_flow import record_locked_adoption, validate_for_lock as validate_sick_leave

    leave_sources = await daily_timezone_leaves.load(db, ids, min(w.start for w in windows.values()),
                                                   max(w.end for w in windows.values()))
    calendar_cache = {}
    for detail in details:
        try:
            await validate_piecework(db, task, detail, piecework_items)
        except (PieceworkError, PayrollRuleError) as exc:
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_PIECEWORK_CHANGED', str(exc), status=409) from None
        message = await detail_status(
            db, detail, start, end, windows[detail.employee_id], scheme=scheme, calendar_cache=calendar_cache,
        )
        if message:
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_ATTENDANCE_CHANGED', message, status=409)
        try:
            window = windows[detail.employee_id]
            sick_day_count = None
            if detail.sick_leave_pay_basis is not None:
                employee = await db.get(Employee, detail.employee_id)
                sick_day_count = await resolve_day_count(db, scheme=scheme, employee=employee,
                    start=window.start, end=window.end, calendar_cache=calendar_cache)
            await validate_sick_leave(db, task, detail, piecework_items, window, leave_sources, sick_day_count)
        except (SickLeavePayConfigError, PayrollRuleError, PayrollBasisError) as exc:
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', str(exc), status=409) from None
        from app.services.absence_payroll import validate as validate_absence
        from app.services.payroll_tax_settlement import TaxSettlementError
        try:
            if detail.annual_payroll_basis is None:
                from app.services.annual_payroll import validate as validate_annual
                await validate_annual(db,task,detail)
            await validate_absence(db,task,detail)
        except (AnnualPaymentError,TaxSettlementError) as exc:
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_ANNUAL_CHANGED',str(exc),409) from None
        except PayrollRuleError as exc:
            await db.rollback()
            from app.api.auth import ApiError
            raise ApiError('PAYROLL_ABSENCE_REVIEW_REQUIRED',str(exc),status=409) from None

    from app.services.secondment_payroll import require_reconciled_payroll
    await require_reconciled_payroll(db, details, windows)

    insurance_message = await contribution_review(db, task, details, end)
    if insurance_message:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_INSURANCE_CHANGED', insurance_message, status=409)

    from app.services.payroll_tax_settlement import validate_locked_basis, TaxSettlementError
    try:
        for detail in details:
            employee = await db.get(Employee, detail.employee_id)
            await validate_locked_basis(db, employee, detail, task.period)
    except TaxSettlementError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_TAX_CHANGED', str(exc), status=409)

    try:
        record_locked_adoption(task, details)
    except SickLeavePayConfigError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', str(exc), status=409) from None

    from app.services.comprehensive_hours_payroll import consume as consume_comprehensive_hours
    try:
        for detail in details:
            await consume_comprehensive_hours(db, detail, piecework_items)
    except PayrollRuleError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_COMPREHENSIVE_HOURS_CHANGED', str(exc), status=409) from None

    # 个税台账只在锁定时累加（P3/P4）——试算绝不写入。
    # 否则反复试算会让累计收入虚高，次月个税被多扣。
    try:
        await _accumulate_tax_ledger(db, task, details)
    except TaxSettlementError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_TAX_CHANGED', str(exc), status=409) from None

    for d in details:
        d.status = DETAIL_LOCKED

    task.status = TASK_LOCKED
    task.locked_at = datetime.now(timezone.utc)
    task.locked_by_user_id = principal.user_id
    task.locked_by_login = principal.username

    from app.services.annual_payment_ledger import record as record_annual
    try:
        for detail in details:
            if detail.annual_payroll_basis is not None:
                await record_annual(db,detail,detail.annual_payroll_basis,principal.user_id)
    except AnnualPaymentError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_ANNUAL_CHANGED',str(exc),409) from None

    await db.commit()
    return {
        "task_id": task.id,
        "status": task.status,
        "employee_count": count,
        "message": (
            f"已锁定 {task.period} 的工资，共 {count} 人。"
            f"锁定后金额不可修改；如需修正请创建调整单。"
        ),
        "idempotent": False,
    }


# ---------- 调整单 ----------
async def _require_current_wages(db, details):
    """原明细锁等待结束后另读一次，防止按等待前的旧工资发条或追加调整。"""
    ids = {row.id for row in details}
    current = set(await db.scalars(select(PayrollCurrentDetail.detail_id).where(
        PayrollCurrentDetail.detail_id.in_(ids))))
    if current != ids:
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_DETAIL_REPLACED', '这份工资已有新版，请刷新后核对当前工资明细。', 409)


@router.post("/payroll/details/{detail_id}/adjustments", status_code=201)
async def create_adjustment(
    detail_id: int,
    payload: AdjustmentRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    """追加调整单（P3：锁定后只增不改）。"""
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")
    if not principal.has_permission("payroll:adjust"):
        raise Forbidden("payroll:adjust")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    access = await employee_access(db, principal)
    detail = await access.record(db, PayrollDetail, detail_id, "工资单不存在或无权访问")

    # 等待工资单或员工资料时可能已被收权；真正保存前重新核对登录。
    # 采用不阻塞账号员工关联的锁，与试算、锁定沿用同一员工顺序。
    from app.services.attendance_freshness import lock_employees
    await lock_employees(db, [detail.employee_id], no_key=True)
    detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.id == detail_id)
        .with_for_update().execution_options(populate_existing=True))
    if detail is None:
        raise NotFound("工资单不存在或无权访问")
    from app.core.login_access import current_login
    if principal.session_version is not None:
        await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    await access.require_ids(db, [detail.employee_id], "工资单不存在或无权访问")
    await require_whole_payroll(db, access, detail)

    await _require_current_wages(db, [detail])
    # 旧页面没有带末笔编号时，只允许在从未调整过的工资上登记第一笔。
    latest = await db.scalar(select(func.max(PayrollAdjustment.id)).where(PayrollAdjustment.detail_id == detail.id))
    if (payload.expected_last_adjustment_id or 0) != (latest or 0):
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_ADJUSTMENT_CHANGED', '这份工资已有新的调整记录，请重新核对，避免重复补发或扣回。', status=409)

    if (not payload.amount.is_finite() or (payload.adjust_type == "supplement" and payload.amount <= 0)
            or (payload.adjust_type == "reversal" and payload.amount >= 0)
            or payload.amount.copy_abs() > Decimal("999999999999.99")
            or payload.amount != payload.amount.quantize(Decimal("0.01"))):
        from app.api.auth import ApiError
        raise ApiError('PAYROLL_ADJUSTMENT_AMOUNT', '请核对补发或扣回方向。金额最多填 12 位整数和 2 位小数。', 422)

    try:
        validate_adjustment(
            adjust_type=payload.adjust_type,
            amount=payload.amount,
            reason=payload.reason,
            detail_status=detail.status,
        )
    except PayrollStateError as e:
        raise NotFound(e.message)

    adj = PayrollAdjustment(
        detail_id=detail.id,
        adjust_type=payload.adjust_type,
        amount=payload.amount,
        reason=payload.reason,
        status="pending",
    )
    db.add(adj)
    detail.status = "adjusted"
    await db.commit()
    await db.refresh(adj)

    return {
        "id": adj.id,
        "detail_id": detail.id,
        "adjust_type": adj.adjust_type,
        "amount": str(adj.amount),
        "message": "工资调整已登记，原工资保留。请核对调整后的实发金额，付款需另行办理。",
    }


# ---------- 查询 ----------
async def _draft_refresh_message(db, task, details):
    from app.services.absence_payroll import validate as validate_absence
    from app.services.payroll_employment import detail_status
    from app.services.payroll_tax_settlement import TaxSettlementError

    start, end = period_bounds(task.period)
    scheme = await db.get(SalaryScheme, task.scheme_id)
    message = await contribution_review(db, task, details, end)
    if message:
        return message
    try:
        windows = await attendance_windows(db, [d.employee_id for d in details], task.period)
    except ValueError as exc:
        return str(exc)
    calendar_cache = {}
    for detail in details:
        message = await detail_status(
            db, detail, start, end, windows[detail.employee_id], scheme=scheme, calendar_cache=calendar_cache,
        )
        if message:
            return message
        try:
            await validate_absence(db, task, detail)
        except (PayrollRuleError, AnnualPaymentError, TaxSettlementError) as exc:
            return str(exc)
    return None


@router.post('/payroll/details/{detail_id}/sick-leave-review', status_code=201)
async def review_sick_leave(detail_id: int, payload: SickLeaveReviewRequest, request: Request,
                            db: DbSession, principal: CurrentPrincipal) -> dict:
    from app.api.auth import ApiError
    from app.core.login_access import current_login
    from app.services.attendance_freshness import lock_employees, lock_payroll_key, lock_sources
    from app.services.payroll_employment import detail_status
    from app.services.sick_leave_pay import SickLeavePayConfigError
    from app.services.sick_leave_payroll_flow import apply_review, build_quote, load_unsettled_attendance
    from app.services.sick_leave_payroll_review import SickLeavePayrollReviewConflict, save_review

    for code in ('payroll:read', 'payroll:sick_leave_assess'):
        if not principal.has_permission(code):
            raise Forbidden(code)
    require_visible(principal, 'payroll:view_amount', 'payroll')
    access = await employee_access(db, principal)
    missing = '工资单不存在或无权访问'
    detail = await access.record(db, PayrollDetail, detail_id, missing)
    await require_whole_payroll(db, access, detail)
    task = await db.get(PayrollTask, detail.task_id)
    if task is None:
        raise NotFound(missing)
    await lock_sources(db)
    await lock_payroll_key(db, task.idempotency_key)
    employees = {eid for eid in (detail.employee_id, principal.employee_id) if eid is not None}
    await lock_employees(db, employees, no_key=True)
    if principal.session_version is not None:
        await current_login(request, db, lock=True)
    task = await db.get(PayrollTask, task.id, populate_existing=True)
    detail = await db.get(PayrollDetail, detail_id, populate_existing=True)
    if detail is None or task is None:
        raise NotFound(missing)
    access = await employee_access(db, principal)
    await access.require_ids(db, [detail.employee_id], missing)
    await require_whole_payroll(db, access, detail)
    try:
        if task.status != TASK_CALCULATED or detail.status != 'draft' or detail.sick_leave_pay_basis is None:
            raise SickLeavePayrollReviewConflict('这份工资已锁定或没有可核对的病假工资，请重新打开工资任务。')
        old = detail.sick_leave_pay_basis['quote']
        if old['quote_ref'] != payload.quote_ref:
            raise SickLeavePayrollReviewConflict('本次病假工资依据已变化，请重新打开工资明细后核对。')
        scheme = await db.get(SalaryScheme, task.scheme_id, populate_existing=True)
        window = (await attendance_windows(db, [detail.employee_id], task.period))[detail.employee_id]
        start, end = period_bounds(task.period)
        message = await detail_status(db, detail, start, end, window, scheme=scheme)
        if message:
            raise SickLeavePayrollReviewConflict(message)
        person = await db.get(Employee, detail.employee_id)
        day_count = await resolve_day_count(db, scheme=scheme, employee=person, start=window.start, end=window.end)
        attendance = await load_unsettled_attendance(db, employee_id=person.id, start=window.start, end=window.end)
        rows = (await db.scalars(select(SalaryItem).where(SalaryItem.scheme_id == task.scheme_id))).all()
        items = [CalcItem(code=row.code, name=row.name, formula=row.formula, item_type=row.item_type,
                         calc_order=row.calc_order, taxable=row.taxable, allow_negative=row.allow_negative) for row in rows]
        quote = await build_quote(db, employee_id=person.id, scheme_id=task.scheme_id, period=task.period,
            attendance=attendance, day_count=day_count, items=items, original=old['original'])
        if quote != old:
            raise SickLeavePayrollReviewConflict('病假、参保地或工资设置已变化，请重新试算后核对。')
        reviewed_days = [row.review_values() for row in payload.days]
        await apply_review(db, quote, attendance, reviewed_days)
        review = await save_review(db, detail_id=detail_id, quote_ref=payload.quote_ref, reviewed_days=reviewed_days,
                                   actor_id=principal.user_id, expected_version_id=payload.expected_version_id)
    except SickLeavePayrollReviewConflict as exc:
        await db.rollback()
        raise ApiError('PAYROLL_SICK_LEAVE_REVIEW_CHANGED', str(exc), 409) from None
    except (SickLeavePayConfigError, PayrollRuleError, PayrollBasisError, ValueError) as exc:
        await db.rollback()
        raise ApiError('PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', str(exc), 409) from None
    result = dict(id=review.id, version=review.version, quote_ref=review.quote_ref)
    await db.commit()
    return result


@router.get("/payroll/details/{detail_id}", response_model=dict)
async def get_detail(
    detail_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """工资单详情——含每个薪资项的公式，满足"可解释"。"""
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")

    access = await employee_access(db, principal)
    detail = await access.record(db, PayrollDetail, detail_id, "工资单不存在或无权访问")
    await require_whole_payroll(db, access, detail)

    emp = await db.get(Employee, detail.employee_id)
    items = (
        await db.execute(
            select(PayrollDetailItem)
            .where(PayrollDetailItem.detail_id == detail_id)
            .order_by(PayrollDetailItem.id)
        )
    ).scalars().all()
    adjustments = (
        await db.execute(
            select(PayrollAdjustment).where(PayrollAdjustment.detail_id == detail_id).order_by(PayrollAdjustment.id)
        )
    ).scalars().all()

    adj_amounts = [a.amount for a in adjustments]
    final_net = net_after_adjustments(detail.net_pay, adj_amounts)
    refresh_message = None
    if detail.status == "draft":
        task = await db.get(PayrollTask, detail.task_id)
        if task and task.status == TASK_CALCULATED:
            refresh_message = await _draft_refresh_message(db, task, [detail])
    from app.services.sick_leave_payroll_flow import detail_view as sick_leave_detail_view
    from app.services.sick_leave_payroll_review import latest_review
    sick_leave = None
    if detail.sick_leave_pay_basis is not None and field_mode(principal, 'payroll:view_amount', 'payroll') == 'visible':
        from app.models.sick_leave_payroll_review import SickLeavePayrollReview
        adopted_id = detail.sick_leave_pay_basis['review_id']
        if detail.status == 'draft':
            review = await latest_review(db, detail.id)
        elif adopted_id is not None:
            review = await db.get(SickLeavePayrollReview, adopted_id)
        else:
            review = None
        sick_leave = sick_leave_detail_view(detail, review)

    return payroll_management_view({
        "attendance_needs_refresh": bool(refresh_message),
        "attendance_message": refresh_message,
        "id": detail.id,
        "employee_id": detail.employee_id,
        "employee_name": emp.name if emp else "",
        "period": detail.period,
        "status": detail.status,
        "gross_pay": str(detail.gross_pay),
        "si_employee": str(detail.si_employee),
        "hf_employee": str(detail.hf_employee),
        "tax": str(detail.tax),
        "tax_explanation": detail.tax_snapshot.get("explanation") if isinstance(detail.tax_snapshot, dict) else None,
        "attendance_period": statement_dates(detail),
        "attendance_explanation": payroll_explanation(detail),
        "piecework_explanation": piecework_explanation(detail),
        "salary_rate_explanation": salary_management_explanation(
            detail, include_overtime=field_mode(principal, 'payroll:view_amount', 'payroll') == 'visible'),
        "annual_explanation": annual_explanation(detail),
        **({'sick_leave': sick_leave} if sick_leave is not None else {}),
        "net_pay": str(detail.net_pay),
        "final_net_pay": str(final_net),
        "items": [
            {
                "code": i.item_code, "name": i.item_name,
                "amount": str(i.amount), "item_type": i.item_type,
                "formula": i.formula_used,
            }
            for i in items
        ],
        "adjustments": [
            {
                "id": a.id, "type": a.adjust_type, "amount": str(a.amount),
                "reason": a.reason, "status": a.status,
            }
            for a in adjustments
        ],
    }, principal)


@router.get("/payroll/tasks", response_model=list[dict])
async def list_tasks(
    db: DbSession,
    principal: CurrentPrincipal,
    period: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")

    access = await employee_access(db, principal)
    summaries = {}
    # 先按工资明细合并调整，避免多次补发时重复计算原工资和个税。
    # 只在当前有效且可见的工资明细上加入调整，历史版和其他部门不参与合计。
    adjustments = (select(PayrollAdjustment.detail_id.label("detail_id"),
                          func.sum(PayrollAdjustment.amount).label("amount"))
                   .group_by(PayrollAdjustment.detail_id).subquery())
    net = func.sum(PayrollDetail.net_pay + func.coalesce(adjustments.c.amount, 0)).label("net")
    visible_details = PayrollDetail.employee_id.in_(access.employee_ids())
    stmt = select(PayrollTask).order_by(PayrollTask.period.desc(), PayrollTask.id.desc())
    if not access.unrestricted:
        visible_details = visible_details & ~split_payroll_predicate()
        grouped = (select(PayrollDetail.task_id.label("task_id"), func.count(PayrollDetail.id).label("employee_count"),
                          net, func.sum(PayrollDetail.tax).label("tax"))
                   .outerjoin(adjustments, adjustments.c.detail_id == PayrollDetail.id)
                   .where(current_payroll_detail(), visible_details)
                   .group_by(PayrollDetail.task_id).subquery())
        stmt = stmt.join(grouped, grouped.c.task_id == PayrollTask.id)
        summary_rows = (await db.execute(select(grouped))).all()
        summaries = {r.task_id: r for r in summary_rows}
    if period:
        stmt = stmt.where(PayrollTask.period == period)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()

    listed_ids = [t.id for t in rows]
    partial = set()
    if listed_ids and access.unrestricted:
        active_totals = await db.execute(select(
            PayrollDetail.task_id, func.count(PayrollDetail.id).label("employee_count"),
            net, func.sum(PayrollDetail.tax).label("tax"),
        ).outerjoin(adjustments, adjustments.c.detail_id == PayrollDetail.id)
          .where(PayrollDetail.task_id.in_(listed_ids), current_payroll_detail())
          .group_by(PayrollDetail.task_id)
          .having(or_(func.max(PayrollDetail.revision_no) > 1, func.count(adjustments.c.detail_id) > 0)))
        summaries = {row.task_id: row for row in active_totals}
    elif listed_ids:
        partial = set(await db.scalars(select(PayrollDetail.task_id).distinct().where(
            PayrollDetail.task_id.in_(listed_ids), current_payroll_detail(), ~visible_details)))
    freshness = {}
    for task in rows:
        if task.status != TASK_CALCULATED:
            continue
        task_details = (await db.execute(select(PayrollDetail).where(
            PayrollDetail.task_id == task.id, current_payroll_detail(), visible_details))).scalars().all()
        message = await _draft_refresh_message(db, task, task_details)
        if message:
            freshness[task.id] = message
    labels = {
        TASK_DRAFT: "草稿", TASK_CALCULATED: "试算完成",
        TASK_LOCKED: "已锁定", "void": "已作废",
    }
    return payroll_management_view([
        {
            "attendance_needs_refresh": t.id in freshness,
            "attendance_message": freshness.get(t.id),
            "id": t.id, "period": t.period, "status": t.status,
            "reopen_followup": ':reopen=' in t.idempotency_key,
            "status_label": labels.get(t.status, t.status),
            "employee_count": summaries[t.id].employee_count if t.id in summaries else t.employee_count,
            "total_net": str(summaries[t.id].net) if t.id in summaries else (str(t.total_net) if t.total_net is not None else None),
            "total_tax": str(summaries[t.id].tax) if t.id in summaries else (str(t.total_tax) if t.total_tax is not None else None),
            "locked_at": t.locked_at.isoformat() if t.locked_at else None,
            "whole_task_visible": t.id not in partial,
            "locked_by_login": t.locked_by_login if t.status == TASK_LOCKED and t.id not in partial else None,
        }
        for t in rows
    ], principal)

# ---------- 工资条发放 ----------


@router.post("/payroll/details/{detail_id}/payslip", response_model=dict, status_code=201)
async def issue_payslip(
    detail_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """发放工资条（站内）。

    前置：工资单必须已锁定（草稿金额还会变，发出去收不回来）。
    幂等：重复发放返回既有记录，不重复插入。
    """
    if not principal.has_permission("payroll:issue_payslip"):
        raise Forbidden("payroll:issue_payslip")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    access = await employee_access(db, principal)
    detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.id == detail_id,
        PayrollDetail.employee_id.in_(access.employee_ids())).with_for_update(key_share=True))
    if detail is None:
        raise NotFound("工资单不存在或无权访问")
    await require_whole_payroll(db, access, detail)
    employee_ids = [detail.employee_id]

    try:
        assert_can_issue(detail.status)
    except PayslipRuleError as e:
        raise NotFound(e.message)

    existing = (
        await db.execute(
            select(PayslipIssue).where(PayslipIssue.detail_id == detail_id).order_by(PayslipIssue.id).limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        await _recheck_payroll_management_write(request, db, principal, employee_ids=employee_ids)
        # 幂等：不重复插入，HTTP 200 语义由响应体表达
        already, msg = issue_decision(existing.issued_at)
        return {
            "payslip_id": existing.id, "detail_id": detail_id,
            "already_issued": already, "message": msg,
        }

    await _require_current_wages(db, [detail])
    emp = await db.get(Employee, detail.employee_id)
    issue = PayslipIssue(
        detail_id=detail_id, employee_id=detail.employee_id,
        issue_channel="onsite", issued_at=datetime.now(timezone.utc),
    )
    db.add(issue)
    await _recheck_payroll_management_write(request, db, principal, employee_ids=employee_ids)
    await db.commit()

    return {
        "payslip_id": issue.id, "detail_id": detail_id,
        "already_issued": False,
        "message": (
            f"工资条已发放给「{emp.name if emp else detail.employee_id}」"
            f"（{detail.period}）。员工登录后可在「我的工资条」查看。"
        ),
    }

@router.post("/payroll/tasks/{task_id}/issue-payslips", response_model=dict)
async def issue_task_payslips(
    task_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """一键发放本期全部工资条。

    前置：任务已锁定。逐单幂等——已发过的跳过，不重复插入；
    HR 手抖多点几次结果一致。
    """
    if not principal.has_permission("payroll:issue_payslip"):
        raise Forbidden("payroll:issue_payslip")
    require_visible(principal, 'payroll:view_amount', 'payroll')

    access = await employee_access(db, principal)
    task = await _accessible_task(db, principal, access, task_id)
    if task.status != TASK_LOCKED:
        raise NotFound(
            "任务尚未锁定，不能发放工资条。请先试算确认并锁定工资。"
        )

    details = (
        await db.execute(
            select(PayrollDetail).where(PayrollDetail.task_id == task_id, current_payroll_detail())
            .order_by(PayrollDetail.id).with_for_update(key_share=True)
        )
    ).scalars().all()
    if not details:
        raise NotFound("该任务没有任何工资单")
    await _require_current_wages(db, details)
    if any(detail.revision_no > 1 for detail in details):
        from app.api.auth import ApiError
        raise ApiError("PAYROLL_REVISED_TASK_ISSUE_REVIEW", "这批工资已有修订，请按员工和工资版本核对后逐份发放。", 409)

    employee_ids = [detail.employee_id for detail in details]
    issued = 0
    skipped = 0
    now = datetime.now(timezone.utc)
    for d in details:
        exists = (
            await db.execute(
                select(PayslipIssue.id).where(PayslipIssue.detail_id == d.id).limit(1)
            )
        ).scalar_one_or_none()
        if exists is not None:
            skipped += 1
            continue
        db.add(PayslipIssue(
            detail_id=d.id, employee_id=d.employee_id,
            issue_channel="onsite", issued_at=now,
        ))
        issued += 1
    await _recheck_payroll_management_write(
        request, db, principal, employee_ids=employee_ids, message="算薪任务不存在或无权处理",
    )
    await db.commit()

    return {
        "task_id": task_id,
        "issued": issued,
        "skipped": skipped,
        "message": (
            f"本期工资条：新发放 {issued} 人，此前已发 {skipped} 人（已发放的不会重复发放）。"
            f"员工登录后可在「我的工资条」查看。"
        ),
    }


def _require_payslip_access(principal: CurrentPrincipal) -> None:
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "当前账号尚未开通员工中心，请联系人事管理员。")


@router.get("/payroll/my/payslips", response_model=list[dict])
async def my_payslips(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    """员工端：我的工资条（只看自己的，数据权限收紧到本人）。"""
    _require_payslip_access(principal)
    if principal.employee_id is None:
        raise Forbidden("portal:access", "未关联员工，无法查看工资条")

    rows = (
        await db.execute(
            select(PayrollDetail, PayslipIssue)
            .join(PayslipIssue, PayslipIssue.detail_id == PayrollDetail.id)
            .where(PayslipIssue.employee_id == principal.employee_id)
            .order_by(PayrollDetail.period.desc())
        )
    ).all()

    out: list[dict] = []
    for detail, issue in rows:
        adjustments = (
            await db.execute(
                select(PayrollAdjustment).where(
                    PayrollAdjustment.detail_id == detail.id
                )
            )
        ).scalars().all()
        final_net = net_after_adjustments(
            detail.net_pay, [a.amount for a in adjustments]
        )
        out.append({
            "payslip_id": issue.id,
            "detail_id": detail.id,
            "period": detail.period,
            "status": detail.status,
            "issued_at": issue.issued_at.isoformat() if issue.issued_at else None,
            "acknowledged": issue.acknowledged,
            "gross_pay": str(detail.gross_pay),
            "si_employee": str(detail.si_employee),
            "hf_employee": str(detail.hf_employee),
            "tax": str(detail.tax),
            "tax_explanation": detail.tax_snapshot.get("explanation") if isinstance(detail.tax_snapshot, dict) else None,
            "attendance_period": statement_dates(detail),
            "attendance_explanation": payroll_explanation(detail),
            "piecework_explanation": piecework_explanation(detail),
        "salary_rate_explanation": salary_rate_explanation(detail),
        "annual_explanation": annual_explanation(detail),
            "net_pay": str(detail.net_pay),
            "final_net_pay": str(final_net),
        })
    return out


@router.get("/payroll/my/payslips/{detail_id}", response_model=dict)
async def my_payslip_detail(
    detail_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """员工端：工资条明细（含每个薪资项与公式——工资要可解释）。"""
    _require_payslip_access(principal)
    if principal.employee_id is None:
        raise Forbidden("portal:access", "未关联员工，无法查看工资条")

    detail = await db.get(PayrollDetail, detail_id)
    # INV-041：别人的工资单一律 404，不泄露存在性
    if detail is None or detail.employee_id != principal.employee_id:
        raise NotFound("工资条不存在")

    issue = (
        await db.execute(
            select(PayslipIssue).where(PayslipIssue.detail_id == detail_id)
        )
    ).scalar_one_or_none()
    if issue is None:
        raise NotFound("工资条尚未发放")

    items = (
        await db.execute(
            select(PayrollDetailItem)
            .where(PayrollDetailItem.detail_id == detail_id)
            .order_by(PayrollDetailItem.id)
        )
    ).scalars().all()
    adjustments = (
        await db.execute(
            select(PayrollAdjustment).where(
                PayrollAdjustment.detail_id == detail_id
            ).order_by(PayrollAdjustment.id)
        )
    ).scalars().all()

    return {
        "payslip_id": issue.id,
        "period": detail.period,
        "status": detail.status,
        "acknowledged": issue.acknowledged,
        "gross_pay": str(detail.gross_pay),
        "si_employee": str(detail.si_employee),
        "hf_employee": str(detail.hf_employee),
        "tax": str(detail.tax),
        "tax_explanation": detail.tax_snapshot.get("explanation") if isinstance(detail.tax_snapshot, dict) else None,
        "attendance_period": statement_dates(detail),
        "attendance_explanation": payroll_explanation(detail),
        "piecework_explanation": piecework_explanation(detail),
        "salary_rate_explanation": salary_rate_explanation(detail),
        "annual_explanation": annual_explanation(detail),
        "net_pay": str(detail.net_pay),
        "final_net_pay": str(net_after_adjustments(
            detail.net_pay, [a.amount for a in adjustments]
        )),
        "items": [
            {
                "code": i.item_code, "name": i.item_name,
                "amount": str(i.amount), "item_type": i.item_type,
                "formula": i.formula_used,
            }
            for i in items
        ],
        "adjustments": [
            {"type": a.adjust_type, "amount": str(a.amount), "reason": a.reason}
            for a in adjustments
        ],
    }


@router.post("/payroll/my/payslips/{detail_id}/acknowledge", response_model=dict)
async def acknowledge_payslip(
    detail_id: int, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """员工确认已读（单向：确认后不可撤销，作为凭证）。"""
    _require_payslip_access(principal)
    if principal.employee_id is None:
        raise Forbidden("portal:access", "未关联员工，无法确认工资条")

    issue = (
        await db.execute(
            select(PayslipIssue).where(PayslipIssue.detail_id == detail_id)
        )
    ).scalar_one_or_none()
    # 404 不泄露他人工资条存在性
    if issue is None or issue.employee_id != principal.employee_id:
        raise NotFound("工资条不存在")

    if issue.acknowledged:
        await _recheck_payslip_confirmation(request, db, principal, issue.employee_id)
        return {
            "detail_id": detail_id, "acknowledged": True,
            "message": "此前已确认，本次未做修改。",
        }

    issue.acknowledged = True
    await _recheck_payslip_confirmation(request, db, principal, issue.employee_id)
    await db.commit()
    return {
        "detail_id": detail_id, "acknowledged": True,
        "message": "已确认收到工资条。",
    }


@router.get('/payroll/tasks/{task_id}/details')
async def task_details(task_id:int,db:DbSession,principal:CurrentPrincipal,page:int=Query(1,ge=1),page_size:int=Query(50,ge=1,le=200)):
    if not principal.has_permission('payroll:read'):raise Forbidden('payroll:read')
    access=await employee_access(db,principal);task=await _accessible_task(db,principal,access,task_id)
    current = select(PayrollCurrentDetail.detail_id).where(PayrollCurrentDetail.task_id == task_id)
    total, newest = (await db.execute(select(
        func.count(PayrollCurrentDetail.detail_id), func.max(PayrollCurrentDetail.detail_id),
    ).where(PayrollCurrentDetail.task_id == task_id))).one()
    issued = select(PayslipIssue.id).where(PayslipIssue.detail_id == PayrollDetail.id).exists()
    rows=(await db.execute(select(PayrollDetail,Employee,issued).join(Employee,Employee.id==PayrollDetail.employee_id)
        .where(PayrollDetail.id.in_(current)).order_by(PayrollDetail.id).offset((page-1)*page_size).limit(page_size))).all()
    ids=[d.id for d,_,_ in rows]
    item_rows=list((await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id.in_(ids)).order_by(PayrollDetailItem.id))).all())
    adjustment_rows=list((await db.scalars(select(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(ids)))).all())
    count,last= (await db.execute(select(func.count(PayrollAdjustment.id),func.max(PayrollAdjustment.id)).where(
        PayrollAdjustment.detail_id.in_(current)))).one()
    issued_count = await db.scalar(select(func.count(PayslipIssue.id)).where(PayslipIssue.detail_id.in_(current)))
    from app.services.annual_payment_ledger import signed
    from app.models.sick_leave_payroll_review import SickLeavePayrollReview as Review
    from app.services.sick_leave_payroll_flow import detail_view as sick_leave_detail_view
    visible_amount = field_mode(principal, 'payroll:view_amount', 'payroll') == 'visible'
    sick_reviews = {}
    review_token = None
    if visible_amount and task.status == TASK_CALCULATED:
        review_token = tuple((await db.execute(select(func.count(Review.id), func.max(Review.id))
                             .where(Review.detail_id.in_(current)))).one())
        review_ids = [d.id for d, _, _ in rows if d.status == 'draft' and d.sick_leave_pay_basis is not None]
        if review_ids:
            latest = select(Review).where(Review.detail_id.in_(review_ids)).distinct(Review.detail_id) \
                .order_by(Review.detail_id, Review.version.desc())
            sick_reviews = {row.detail_id: row for row in (await db.scalars(latest)).all()}
    elif visible_amount:
        adopted_ids = {d.sick_leave_pay_basis['review_id'] for d, _, _ in rows if d.sick_leave_pay_basis is not None}
        adopted_ids.discard(None)
        if adopted_ids:
            sick_reviews = {row.detail_id: row for row in
                            (await db.scalars(select(Review).where(Review.id.in_(adopted_ids)))).all()}
    messages = {}
    if task.status == TASK_CALCULATED:
        # 同一次分页查看使用整份任务的提示，翻页期间发生参保变更也会要求刷新。
        details = (await db.execute(select(PayrollDetail.employee_id, PayrollDetail.si_employee,
            PayrollDetail.hf_employee, PayrollDetail.insurance_basis).where(PayrollDetail.id.in_(current)))).all()
        _, end = period_bounds(task.period)
        messages = await contribution_messages(db, task, details, end)
    token=signed(dict(task=task.id,status=task.status,updated_at=str(task.updated_at),rule_snapshot=task.rule_snapshot,
        total_net=str(task.total_net),total_tax=str(task.total_tax),count=total,newest_detail=newest,adjustments=[count,last],
        insurance_reviews=messages, issued_count=issued_count, sick_leave_reviews=review_token))
    values=[]
    for detail,employee,payslip_issued in rows:
        adjustments=[r.amount for r in adjustment_rows if r.detail_id==detail.id]
        sick_leave = (sick_leave_detail_view(detail, sick_reviews.get(detail.id))
                      if visible_amount and detail.sick_leave_pay_basis is not None else None)
        values.append(dict(id=detail.id,employee_id=employee.id,employee_no=employee.employee_no,employee_name=employee.name,
            insurance_needs_refresh=employee.id in messages,insurance_message=messages.get(employee.id),
            period=detail.period,status=detail.status,gross_pay=str(detail.gross_pay),tax=str(detail.tax),net_pay=str(detail.net_pay),
            final_net_pay=str(net_after_adjustments(detail.net_pay,adjustments)),annual_explanation=annual_explanation(detail),
            attendance_period=statement_dates(detail),
            salary_rate_explanation=salary_management_explanation(detail, include_overtime=visible_amount),
            payslip_issued=payslip_issued,
            items=[dict(name=r.item_name,amount=str(r.amount),item_type=r.item_type) for r in item_rows if r.detail_id==detail.id],
            **({'sick_leave': sick_leave} if sick_leave is not None else {})))
    return payroll_management_view(dict(task_id=task_id,total=total,read_token=token,items=values),principal)


async def _trial_detail_ids(db, task):
    if task is None:
        return {}
    rows = await db.execute(select(PayrollCurrentDetail.employee_id, PayrollCurrentDetail.detail_id)
                            .where(PayrollCurrentDetail.task_id == task.id))
    return dict(rows.all())


async def _accessible_task(db, principal, access, task_id):
    task = await db.get(PayrollTask, task_id)
    message = "算薪任务不存在或无权处理"
    if task is None:
        raise NotFound(message)
    ids = (await db.scalars(select(PayrollCurrentDetail.employee_id)
                           .where(PayrollCurrentDetail.task_id == task_id))).all()
    if not ids and not access.unrestricted and (principal.employee_id is None or task.created_by != principal.employee_id):
        raise NotFound(message)
    await access.require_ids(db, ids, message)
    if not access.unrestricted and await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == task.id, current_payroll_detail(), split_payroll_predicate()).limit(1)) is not None:
        raise NotFound(message)
    return task
