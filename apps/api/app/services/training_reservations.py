"""管理需要审批的培训名额。申请、名额和正式报名由调用方在同一事务中保存。"""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.api.auth import ApiError
from app.models.system import Employee, User
from app.models.training import TrainingEnrollment, TrainingPlan, TrainingReservation


def conflict(message):
    return ApiError('TRAINING_RESERVATION_CONFLICT', message, 409)


async def occupied(db, plan_id):
    enrolled = select(func.count(TrainingEnrollment.id)).where(TrainingEnrollment.plan_id == plan_id)
    held = select(func.count(TrainingReservation.id)).where(
        TrainingReservation.plan_id == plan_id, TrainingReservation.status == 'held')
    return await db.scalar(select(enrolled.scalar_subquery() + held.scalar_subquery()))


async def locked_plan(db, plan_id):
    return await db.scalar(select(TrainingPlan).where(TrainingPlan.id == plan_id)
                           .with_for_update().execution_options(populate_existing=True))


async def enrollment(db, plan_id, employee_id):
    return await db.scalar(select(TrainingEnrollment).where(
        TrainingEnrollment.plan_id == plan_id, TrainingEnrollment.employee_id == employee_id))


def _identity(instance):
    form = instance.form_snapshot or {}
    plan_id = form.get('training_plan_id')
    employee_id = form.get('applicant_employee_id')
    if (type(employee_id) is not int or type(plan_id) is not int
            or not 1 <= plan_id <= 2_147_483_647 or not 1 <= employee_id <= 2_147_483_647):
        raise conflict('这份申请缺少明确的培训计划或员工，请重新选择培训并提交。')
    return plan_id, employee_id


async def _check_applicant(db, instance, employee_id):
    query = (select(User.id).join(Employee, Employee.id == User.employee_id)
             .where(User.id == instance.applicant_id, User.status == 'active',
                    Employee.id == employee_id, Employee.status.in_(['active', 'probation']))
             .with_for_update(read=True, nowait=True))
    try:
        account = await db.scalar(query)
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        raise conflict('申请人的账号或人事资料正在更新，请稍后重试。') from None
    if account is None:
        raise conflict('申请账号与原员工的对应关系或任职状态已变化，请先联系 HR 核对。')


async def reserve(db, instance):
    plan_id, employee_id = _identity(instance)
    plan = await locked_plan(db, plan_id)
    if plan is None or plan.status != 'published' or plan.training_date < date.today():
        raise conflict('该培训已结束或未开放报名，请重新选择开放的培训。')
    if not plan.approval_required:
        raise conflict('这项培训允许直接报名，请到培训工作台报名。')
    await _check_applicant(db, instance, employee_id)
    if await enrollment(db, plan_id, employee_id):
        raise conflict('你已正式报名，无需再提交申请。')
    previous = await db.scalar(select(TrainingReservation).where(
        TrainingReservation.plan_id == plan_id, TrainingReservation.employee_id == employee_id,
        TrainingReservation.status == 'held'))
    if previous is not None:
        if previous.instance_id == instance.id:
            return
        raise conflict('你已有这项培训的待审批申请，请在“我的申请”查看。')
    if await occupied(db, plan_id) >= plan.capacity:
        raise conflict('这项培训的名额已满，申请未提交。可稍后查看是否有空余名额。')
    db.add(TrainingReservation(instance_id=instance.id, plan_id=plan_id, employee_id=employee_id, status='held'))
    await db.flush()
    from app.services.training_request_names import capture
    capture(instance, plan)


async def confirm(db, instance):
    plan_id, employee_id = _identity(instance)
    plan = await locked_plan(db, plan_id)
    item = await db.scalar(select(TrainingReservation).where(
        TrainingReservation.instance_id == instance.id, TrainingReservation.plan_id == plan_id,
        TrainingReservation.employee_id == employee_id,
        TrainingReservation.status.in_(['held', 'confirmed'])).execution_options(populate_existing=True))
    if item is None:
        raise conflict('这份申请没有对应的预留名额，请退回申请，让员工重新选择计划并提交。')
    if item.status == 'confirmed':
        return
    if plan is None or plan.status != 'published' or not plan.approval_required:
        raise conflict('培训计划状态已变化，请先联系培训负责人核对。')
    await _check_applicant(db, instance, employee_id)
    if await enrollment(db, plan_id, employee_id):
        raise conflict('已有另一条正式报名记录，请先核对原申请。')
    row = TrainingEnrollment(employee_id=employee_id, plan_id=plan_id, status='enrolled')
    db.add(row)
    await db.flush()
    item.enrollment_id = row.id
    item.status = 'confirmed'
    await db.flush()


async def release(db, instance):
    query = select(TrainingReservation).where(
        TrainingReservation.instance_id == instance.id, TrainingReservation.status == 'held')
    plan_id = await db.scalar(query.with_only_columns(TrainingReservation.plan_id))
    if plan_id is None:
        return
    await locked_plan(db, plan_id)
    item = await db.scalar(query.execution_options(populate_existing=True))
    if item is not None:
        item.status = 'released'
        await db.flush()
