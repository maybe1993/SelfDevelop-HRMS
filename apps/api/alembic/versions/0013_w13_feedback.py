"""W13 用户反馈 13 项整改（一）：班次时间/额度规则/调休公休/加班规则/月报。

Revision ID: 0013_w13_feedback
Revises: 0012_w12_feedback
Create Date: 2026-10

1. 班次时间语义升级（反馈①）：start_day_offset/end_day_offset
   （0=当天 1=后一天 -1=前一天）。分钟数模型保留（引擎不变），
   前端录入改为 HH:MM 时间选择器 + 归属日下拉，提交时换算成分钟。
2. 假期类型额度与计算规则（反馈③④⑤⑥）：
   - quota_calc_mode: none/fixed/tenure（反馈④ 年假额度计算方式）
     tenure 规则：按司龄（入职起）分档 annual_tenure_rules JSON：
     [{"years": 1, "days": 5}, {"years": 10, "days": 10}]
   - 调休（compensatory，反馈⑤）： special_kind='compensatory' 额度
     来源于已批准加班，_ot_to_leave_ratio（加班转调休比例，如 1.0），
     quota_from_overtime=true； expiry_months（额度有效期月数，0=不过期）
   - 公休（反馈⑥）：预置 restday 假类，paid=false，额度跟随排班休息日。
3. 加班规则表 overtime_rule（反馈⑨）：场景化管理
   name/code/rule_type(workday/restday/holiday)/calc_base(分钟)/
   min_minutes（起算）、round_minutes（取整）、
   pay_mode（ot_pay 加班费/compensatory 调休/both）、ratio（倍率）、
   compensatory_ratio（转调休比例）、need_approval、status
4. 考勤月报 + 假期额度快照表（反馈⑩）：
   - attendance_month_summary: 员工×月份 汇总（出勤/加班三分/迟到/旷工/请假分类分钟）
   - leave_quota: 员工×假期类型×年度 额度账本（granted/used/来源）
5. 培训计划-课程多对多（反馈⑫）：training_plan_course 关联表；
   TrainingPlan.course_id 保留为首课程（兼容旧代码/迁移数据回填）。
6. 员工考试记录（反馈⑫⑬）：training_exam_attempt
   （plan/paper/员工/答案 JSON/得分/用时，员工端考试入口落地）。
"""
from alembic import op
import sqlalchemy as sa

revision = "0013_w13_feedback"
down_revision = "0012_w12_feedback"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    insp = sa.inspect(op.get_bind())
    if table not in set(insp.get_table_names()):
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    # ---- 反馈⑬：课程讲师与内容大纲 ----
    cols = _existing("training_course")
    if "lecturer" not in cols:
        op.add_column(
            "training_course",
            sa.Column("lecturer", sa.String(64), nullable=True, comment="授课讲师"),
        )
    if "content_outline" not in cols:
        op.add_column(
            "training_course",
            sa.Column("content_outline", sa.Text(), nullable=True, comment="课程内容/大纲"),
        )

    # ---- 反馈①：班次时间归属日偏移 ----
    cols = _existing("attendance_shift")
    if "start_day_offset" not in cols:
        op.add_column(
            "attendance_shift",
            sa.Column("start_day_offset", sa.Integer(), nullable=False, server_default="0",
                      comment="上班时间归属日：0当天/1后一天/-1前一天"),
        )
    if "end_day_offset" not in cols:
        op.add_column(
            "attendance_shift",
            sa.Column("end_day_offset", sa.Integer(), nullable=False, server_default="0",
                      comment="下班时间归属日：0当天/1后一天/-1前一天"),
        )

    # ---- 反馈③④⑤⑥：假期类型额度计算/调休/公休规则 ----
    cols = _existing("leave_type")
    new_cols = {
        "quota_calc_mode": sa.Column("quota_calc_mode", sa.String(16), nullable=False,
                                     server_default="none",
                                     comment="none无额度/fixed固定额度/tenure按司龄计算"),
        "annual_tenure_rules": sa.Column("annual_tenure_rules", sa.Text(), nullable=True,
                                         comment='司龄分档 JSON [{"years":1,"days":5},...]，'
                                                 'tenure 模式使用'),
        "special_kind": sa.Column("special_kind", sa.String(16), nullable=False,
                                  server_default="normal",
                                  comment="normal普通/compensatory调休（额度来自加班）"),
        "ot_type_scope": sa.Column("ot_type_scope", sa.String(16), nullable=True,
                                   comment="调休可抵扣的加班类型：all/workday/restday/holiday"),
        "ot_to_leave_ratio": sa.Column("ot_to_leave_ratio", sa.Numeric(6, 2), nullable=False,
                                        server_default="1",
                                        comment="加班时长→调休时长比例"),
        "expiry_months": sa.Column("expiry_months", sa.Integer(), nullable=False, server_default="0",
                                   comment="额度有效期（月），0=不过期"),
        "is_public_rest": sa.Column("is_public_rest", sa.Boolean(), nullable=False,
                                    server_default=sa.text("false"),
                                    comment="公休：额度随排班休息日，不参与请假扣薪"),
    }
    for name, col in new_cols.items():
        if name not in cols:
            op.add_column("leave_type", col)

    # 反馈⑥：预置公休假类（幂等）
    if "leave_type" in _tables():
        op.execute(
            "INSERT INTO leave_type (key, name, paid, unit, annual_quota, quota_mode, "
            "allow_half_day, gender_limit, min_unit, max_continuous_days, advance_notice_days, "
            "require_proof, quota_calc_mode, special_kind, is_public_rest, remark, status) "
            "SELECT 'restday', '公休', false, 'day', NULL, 'none', false, 'none', 'day', "
            "0, 0, false, 'none', 'normal', true, '公休：随排班休息日，不计薪不扣薪', 'active' "
            "WHERE NOT EXISTS (SELECT 1 FROM leave_type WHERE key = 'restday')"
        )
        op.execute(
            "UPDATE leave_type SET special_kind = 'compensatory', quota_calc_mode = 'none', "
            "ot_to_leave_ratio = 1, paid = true "
            "WHERE key = 'compensatory' AND special_kind = 'normal'"
        )

    # ---- 反馈⑨：加班规则表 ----
    if "overtime_rule" not in _tables():
        op.create_table(
            "overtime_rule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False, unique=True),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("rule_type", sa.String(16), nullable=False,
                      comment="workday工作日/restday休息日/holiday法定节假日"),
            sa.Column("min_minutes", sa.Integer(), nullable=False, server_default="30",
                      comment="加班起算分钟数"),
            sa.Column("round_minutes", sa.Integer(), nullable=False, server_default="30",
                      comment="取整粒度（分钟），向下取整"),
            sa.Column("pay_mode", sa.String(16), nullable=False, server_default="ot_pay",
                      comment="ot_pay加班费/compensatory调休/both两者"),
            sa.Column("ratio", sa.Numeric(6, 3), nullable=False, server_default="1.5",
                      comment="加班费倍率"),
            sa.Column("compensatory_ratio", sa.Numeric(6, 2), nullable=False, server_default="1",
                      comment="转调休比例（时长换算）"),
            sa.Column("need_approval", sa.Boolean(), nullable=False, server_default=sa.text("true"),
                      comment="是否需审批"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )

    # ---- 反馈⑩：考勤月报汇总表 ----
    if "attendance_month_summary" not in _tables():
        op.create_table(
            "attendance_month_summary",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(),
                      sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("period", sa.String(7), nullable=False, comment="YYYY-MM"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("should_come_days", sa.Numeric(5, 1), nullable=False, server_default="0"),
            sa.Column("actual_days", sa.Numeric(5, 1), nullable=False, server_default="0"),
            sa.Column("workday_ot_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("restday_ot_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("holiday_ot_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("late_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("early_leave_minutes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("absent_days", sa.Numeric(5, 1), nullable=False, server_default="0"),
            sa.Column("missing_punch_days", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("leave_days_by_type", sa.Text(), nullable=True,
                      comment='按假别请假天数字典 JSON {"annual":1.5,...}'),
            sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("employee_id", "period", name="uq_att_month_emp_period"),
        )

    # ---- 反馈④⑤⑩：假期额度账本 ----
    if "leave_quota" not in _tables():
        op.create_table(
            "leave_quota",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(),
                      sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("leave_type", sa.String(24), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("granted_days", sa.Numeric(6, 2), nullable=False, server_default="0",
                      comment="发放额度（天）"),
            sa.Column("used_days", sa.Numeric(6, 2), nullable=False, server_default="0",
                      comment="已使用（天）"),
            sa.Column("source", sa.String(16), nullable=False, server_default="manual",
                      comment="manual手工/fixed固定/tenure司龄计算/overtime加班转入"),
            sa.Column("remark", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.UniqueConstraint("employee_id", "leave_type", "year",
                                name="uq_leave_quota_emp_type_year"),
        )

    # ---- 反馈⑫：培训计划-课程 多对多 ----
    if "training_plan_course" not in _tables():
        op.create_table(
            "training_plan_course",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("plan_id", sa.Integer(),
                      sa.ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False),
            sa.Column("course_id", sa.Integer(),
                      sa.ForeignKey("training_course.id", ondelete="CASCADE"), nullable=False),
            sa.Column("sort_no", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.UniqueConstraint("plan_id", "course_id", name="uq_plan_course"),
        )
        # 回填存量计划的首课程
        op.execute(
            "INSERT INTO training_plan_course (plan_id, course_id) "
            "SELECT id, course_id FROM training_plan "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM training_plan_course pc WHERE pc.plan_id = training_plan.id)"
        )

    # ---- 反馈⑫⑬：员工考试记录 ----
    if "training_exam_attempt" not in _tables():
        op.create_table(
            "training_exam_attempt",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("plan_id", sa.Integer(),
                      sa.ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False),
            sa.Column("paper_id", sa.Integer(),
                      sa.ForeignKey("exam_paper.id", ondelete="CASCADE"), nullable=False),
            sa.Column("employee_id", sa.Integer(),
                      sa.ForeignKey("employee.id", ondelete="CASCADE"), nullable=False),
            sa.Column("answers", sa.Text(), nullable=False, server_default="{}",
                      comment='答案 JSON {"question_id": "A"}'),
            sa.Column("score", sa.Integer(), nullable=True),
            sa.Column("total_questions", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("correct_count", sa.Integer(), nullable=True),
            sa.Column("duration_seconds", sa.Integer(), nullable=True),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )

    # ---- 反馈⑫：计划挂接考试试卷 ----
    if "plan_exam_paper" not in _tables():
        op.create_table(
            "plan_exam_paper",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("plan_id", sa.Integer(),
                      sa.ForeignKey("training_plan.id", ondelete="CASCADE"), nullable=False),
            sa.Column("paper_id", sa.Integer(),
                      sa.ForeignKey("exam_paper.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.UniqueConstraint("plan_id", name="uq_plan_exam_paper_plan"),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    for t in ("plan_exam_paper", "training_exam_attempt", "training_plan_course",
              "leave_quota", "attendance_month_summary", "overtime_rule"):
        if t in tables:
            op.drop_table(t)
    cols = _existing("training_course")
    for c in ("content_outline", "lecturer"):
        if c in cols:
            op.drop_column("training_course", c)
    cols = _existing("leave_type")
    for c in ("is_public_rest", "expiry_months", "ot_to_leave_ratio", "ot_type_scope",
              "special_kind", "annual_tenure_rules", "quota_calc_mode"):
        if c in cols:
            op.drop_column("leave_type", c)
    cols = _existing("attendance_shift")
    for c in ("end_day_offset", "start_day_offset"):
        if c in cols:
            op.drop_column("attendance_shift", c)
