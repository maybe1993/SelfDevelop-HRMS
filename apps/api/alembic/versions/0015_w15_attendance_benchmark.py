"""W15 考勤体系复刻（iHR360 考勤设置全套文档）：

1. overtime_rule 新增 22 列（加班规则 v2：时长判定/取卡/归属日/满减/适用范围/生效日）
2. 新表：
   - work_calendar          工作日历（按周/按月/无固定休息 + 特殊日期 + 法定同步）
   - attendance_group       排班分组（工作日历+班次+打卡方式+排班专员+适用范围）
   - punch_method           打卡方式（地点/WiFi/考勤机/自主签到）
   - makeup_rule            补卡规则（多规则+适用范围优先级+原因+次数限制）
   - attendance_period      考勤周期（起止日+锁定方式+适用范围）
   - exception_alert_rule   异常提醒规则（对象+周期+提醒日+方式）
   - schedule_compliance    排班合规规则（排班修改窗口+工时预警）
   - attendance_exempt      考勤豁免（员工/部门不参与考勤）
3. leave_type 补列：min_minutes/step_minutes/count_mode（按工作日/自然日）
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_w15_attendance_benchmark"
down_revision = "0014_w14_feedback"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    insp = sa.inspect(op.get_bind())
    if table not in set(insp.get_table_names()):
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


TS_DEFAULT = dict(server_default=sa.text("now()"), nullable=False)


def upgrade() -> None:
    # ---- 1. overtime_rule v2 ----
    cols = _existing("overtime_rule")
    ot_new: list[tuple[str, sa.types.TypeEngine, dict]] = [
        ("scope_type", sa.String(16), dict(nullable=False, server_default="department",
         comment="适用范围类型 employee/position/department")),
        ("scope_values", sa.Text(), dict(nullable=True, comment="适用范围值 JSON 数组")),
        ("judge_mode", sa.String(32), dict(nullable=False, server_default="approval_only",
         comment="时长判定方式（4 场景）")),
        ("punch_window_start_min", sa.Integer(), dict(nullable=False, server_default="60",
         comment="加班开始取卡范围（分钟）")),
        ("punch_window_end_min", sa.Integer(), dict(nullable=False, server_default="60",
         comment="加班结束取卡范围（分钟）")),
        ("overlap_punch_required", sa.Boolean(), dict(nullable=False, server_default="false",
         comment="重叠时段打卡开关")),
        ("step_minutes", sa.Integer(), dict(nullable=False, server_default="30",
         comment="加班步长（分钟）")),
        ("max_minutes_per_day", sa.Integer(), dict(nullable=False, server_default="0",
         comment="单日最大有效时长（分钟）")),
        ("belong_mode", sa.String(24), dict(nullable=False, server_default="natural_split",
         comment="加班时长归属日（6 场景）")),
        ("fixed_belong_mode", sa.String(16), dict(nullable=False, server_default="schedule_day",
         comment="固定加班归属日 natural_split/schedule_day")),
        ("type_judge", sa.String(20), dict(nullable=False, server_default="self",
         comment="加班类型判定 self/schedule_calendar/work_calendar")),
        ("carry_mode", sa.String(20), dict(nullable=False, server_default="belong_date",
         comment="结转时间（4 方式）")),
        ("min_apply_hours", sa.Numeric(6, 2), dict(nullable=False, server_default="0",
         comment="限制申请时长 ≥ X 小时")),
        ("apply_in_advance_days", sa.Integer(), dict(nullable=False, server_default="0",
         comment="至少提前 N 天申请")),
        ("apply_max_defer_days", sa.Integer(), dict(nullable=False, server_default="0",
         comment="至多补请 M 天前")),
        ("max_minutes_per_week", sa.Integer(), dict(nullable=False, server_default="0",
         comment="每周加班上限（分钟）")),
        ("show_month_accumulate", sa.Boolean(), dict(nullable=False, server_default="false",
         comment="申请单显示当月加班时长")),
        ("rest_deduct_mode", sa.String(16), dict(nullable=False, server_default="none",
         comment="休息扣除方式 self_decide/none/direct")),
        ("rest_when", sa.String(12), dict(nullable=False, server_default="on_calc",
         comment="何时扣除 on_submit/on_calc")),
        ("rest_deduct_scope", sa.String(16), dict(nullable=False, server_default="shift_segment",
         comment="扣除设置 shift_segment/fixed_segment/fixed_amount")),
        ("rest_fixed_segments", sa.Text(), dict(nullable=True,
         comment='固定时间段 JSON [["HH:MM","HH:MM"]]')),
        ("rest_reduce_full_minutes", sa.Integer(), dict(nullable=False, server_default="0",
         comment="满减每次满 X 分钟")),
        ("rest_reduce_deduct_minutes", sa.Integer(), dict(nullable=False, server_default="0",
         comment="满减扣除 Y 分钟")),
        ("business_trip_punch_mode", sa.String(16), dict(nullable=False, server_default="system_overlap",
         comment="公出加班取卡方式")),
        ("effective_date", sa.Date(), dict(nullable=True,
         comment="规则生效日期（不可早于 3 个月前）")),
    ]
    for name, col, spec in ot_new:
        if name in cols:
            continue
        op.add_column("overtime_rule", sa.Column(name, col, **spec))

    if _tables().isdisjoint({"work_calendar"}):
        op.create_table(
            "work_calendar",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, unique=True,
                      comment="日历名称（唯一）"),
            sa.Column("rest_kind", sa.String(16), nullable=False, server_default="weekly",
                      comment="按周 weekly/按月 monthly/无固定 none"),
            sa.Column("rest_weekdays", sa.String(16), nullable=True,
                      comment="按周休息：如 '5,6'（周六周日）"),
            sa.Column("rest_month_days", sa.String(64), nullable=True,
                      comment="按月休息：如 '1,8,15,22'"),
            sa.Column("sync_legal_holiday", sa.Boolean(), nullable=False, server_default="true",
                      comment="遇法定节假日自动排休"),
            sa.Column("rest_shift_id", sa.Integer(), nullable=True,
                      comment="休班次（排休时自动排成该班次）"),
            sa.Column("special_dates", sa.Text(), nullable=True,
                      comment='特殊日期 JSON [{"date":"2026-05-01","to_rest":true}]'),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false",
                      comment="默认日历"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="工作日历（复刻 iHR360：按周/按月/无固定休息+特殊日期）",
        )

    if _tables().isdisjoint({"attendance_group"}):
        op.create_table(
            "attendance_group",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False,
                      comment="排班分组名称"),
            sa.Column("calendar_id", sa.Integer(),
                      sa.ForeignKey("work_calendar.id", ondelete="SET NULL"),
                      nullable=True, comment="引用工作日历"),
            sa.Column("shift_ids", sa.Text(), nullable=True,
                      comment="可用班次 JSON 数组，空=全部"),
            sa.Column("default_shift_id", sa.Integer(), nullable=True,
                      comment="本组默认班次"),
            sa.Column("punch_method_ids", sa.Text(), nullable=True,
                      comment="打卡方式 JSON 数组"),
            sa.Column("specialist_user_id", sa.Integer(), nullable=True,
                      comment="排班专员（空=HR 排班）"),
            sa.Column("scope_type", sa.String(16), nullable=False, server_default="department",
                      comment="适用范围 employee/position/department"),
            sa.Column("scope_values", sa.Text(), nullable=True,
                      comment="适用范围值 JSON"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active",
                      comment="active/disabled"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="排班分组（出勤时间/空间条件类似的员工统一排班）",
        )

    if _tables().isdisjoint({"punch_method"}):
        op.create_table(
            "punch_method",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, comment="方案名称"),
            sa.Column("kind", sa.String(16), nullable=False,
                      comment="location地点/wifi/机器考勤机/self自主签到"),
            sa.Column("latitude", sa.Numeric(10, 6), nullable=True),
            sa.Column("longitude", sa.Numeric(10, 6), nullable=True),
            sa.Column("radius_meters", sa.Integer(), nullable=True,
                      comment="打卡半径（米），地点考勤用"),
            sa.Column("wifi_name", sa.String(64), nullable=True),
            sa.Column("wifi_mac", sa.String(32), nullable=True),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="打卡方式（地点/WiFi/考勤机/自主签到，可并行）",
        )

    if _tables().isdisjoint({"makeup_rule"}):
        op.create_table(
            "makeup_rule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, comment="规则名称"),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false",
                      comment="默认规则（兜底，不可删）"),
            sa.Column("allow_makeup", sa.Boolean(), nullable=False, server_default="true",
                      comment="是否允许补卡"),
            sa.Column("require_reason", sa.Boolean(), nullable=False, server_default="false",
                      comment="补卡原因必填"),
            sa.Column("reasons", sa.Text(), nullable=True,
                      comment='可选补卡原因 JSON ["忘打卡",...]'),
            sa.Column("belong_mode", sa.String(16), nullable=False, server_default="schedule_day",
                      comment="补卡归属：schedule_day排班日/natural_day自然日"),
            sa.Column("monthly_limit", sa.Integer(), nullable=False, server_default="0",
                      comment="每月补卡次数上限，0=不限"),
            sa.Column("daily_limit", sa.Integer(), nullable=False, server_default="0",
                      comment="每日补卡次数上限，0=不限"),
            sa.Column("defer_days_limit", sa.Integer(), nullable=False, server_default="0",
                      comment="仅允许补 N 天内的卡，0=不限"),
            sa.Column("work_time_only", sa.Boolean(), nullable=False, server_default="false",
                      comment="仅允许补工作时间内的卡"),
            sa.Column("scope_type", sa.String(16), nullable=False, server_default="department"),
            sa.Column("scope_values", sa.Text(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="补卡规则（多规则+适用范围优先级：员工>职位>职级>部门>员工类型）",
        )

    if _tables().isdisjoint({"attendance_period"}):
        op.create_table(
            "attendance_period",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, unique=True),
            sa.Column("start_day", sa.Integer(), nullable=False,
                      comment="周期开始日（1-31，可跨月）"),
            sa.Column("end_day", sa.Integer(), nullable=False,
                      comment="周期结束日（次月 N 号用负数或>31 表达由 start_day+period 推算）"),
            sa.Column("cross_month", sa.Boolean(), nullable=False, server_default="false",
                      comment="是否跨自然月"),
            sa.Column("lock_mode", sa.String(8), nullable=False, server_default="manual",
                      comment="月报锁定 manual手动/auto自动"),
            sa.Column("auto_lock_days", sa.Integer(), nullable=True,
                      comment="自动锁定：周期结束后 N 天"),
            sa.Column("require_confirm", sa.Boolean(), nullable=False, server_default="false",
                      comment="月报需员工确认"),
            sa.Column("lock_restrict", sa.Boolean(), nullable=False, server_default="false",
                      comment="锁定后限制申请单据"),
            sa.Column("locked_types", sa.String(128), nullable=True,
                      comment="锁定后禁止申请的单据类型，逗号分隔"),
            sa.Column("scope_type", sa.String(16), nullable=False, server_default="all",
                      comment="all全体/department/position/employee_type"),
            sa.Column("scope_values", sa.Text(), nullable=True),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false",
                      comment="默认周期（仅一个，自然月 1 号至月底）"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="考勤周期（多周期+锁定方式+月报确认）",
        )

    if _tables().isdisjoint({"exception_alert_rule"}):
        op.create_table(
            "exception_alert_rule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("target", sa.String(16), nullable=False,
                      comment="提醒对象 employee/mgr_leader/dept_leader/schedule_specialist"),
            sa.Column("cycle", sa.String(8), nullable=False, server_default="week",
                      comment="提醒周期 day/week/month"),
            sa.Column("weekdays", sa.String(16), nullable=True,
                      comment="按周提醒日 '1,3,5'（周一~周日）"),
            sa.Column("month_day", sa.Integer(), nullable=True, comment="按月提醒日"),
            sa.Column("scope", sa.String(16), nullable=False, server_default="this_week",
                      comment="提醒范围 this_week/last_week/last_workday/this_month/last_month"),
            sa.Column("channels", sa.String(64), nullable=False, server_default="app",
                      comment="提醒方式 app/email（本系统支持渠道）"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="考勤异常提醒规则（对象×周期×范围×方式）",
        )

    if _tables().isdisjoint({"schedule_compliance"}):
        op.create_table(
            "schedule_compliance",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("edit_window", sa.String(24), nullable=False, server_default="this_month",
                      comment="排班修改窗口 last_month/this_month/next_n_days/day_of_month"),
            sa.Column("edit_window_days", sa.Integer(), nullable=True,
                      comment="窗口参数：N 天或每月 N 号"),
            sa.Column("weekly_warn_hours", sa.Numeric(5, 1), nullable=True,
                      comment="每周排班工时预警（小时）"),
            sa.Column("period_warn_hours", sa.Numeric(6, 1), nullable=True,
                      comment="每考勤周期排班工时预警"),
            sa.Column("ot_block_hours", sa.Numeric(6, 1), nullable=True,
                      comment="周期加班+加班申请超过 X 小时禁止排班"),
            sa.Column("notify_employee", sa.Boolean(), nullable=False, server_default="false",
                      comment="排班变更通知员工本人"),
            sa.Column("notify_specialist", sa.Boolean(), nullable=False, server_default="false",
                      comment="通知排班专员"),
            sa.Column("scope_type", sa.String(16), nullable=False, server_default="all"),
            sa.Column("scope_values", sa.Text(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="排班合规规则（排班修改窗口+工时预警+加班合规）",
        )

    if _tables().isdisjoint({"attendance_exempt"}):
        op.create_table(
            "attendance_exempt",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("target_type", sa.String(16), nullable=False,
                      comment="employee/department"),
            sa.Column("target_id", sa.Integer(), nullable=False,
                      comment="员工或部门 id"),
            sa.Column("reason", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.UniqueConstraint("target_type", "target_id", name="uq_att_exempt_target"),
            comment="考勤豁免（员工/部门不参与考勤统计）",
        )

    # ---- 3. leave_type 补列（休假规则文档：请假时长计算/步长） ----
    lc = _existing("leave_type")
    if "count_mode" not in lc:
        op.add_column("leave_type", sa.Column(
            "count_mode", sa.String(16), nullable=False, server_default="workday",
            comment="请假时长计算 workday按工作日/natural_day按自然日"))
    if "min_minutes" not in lc:
        op.add_column("leave_type", sa.Column(
            "min_minutes", sa.Integer(), nullable=False, server_default="0",
            comment="最小请假时长（分钟），0=不限"))
    if "step_minutes" not in lc:
        op.add_column("leave_type", sa.Column(
            "step_minutes", sa.Integer(), nullable=False, server_default="0",
            comment="请假步长（分钟），0=不限"))


def downgrade() -> None:
    cols = _existing("overtime_rule")
    for name in (
        "effective_date", "business_trip_punch_mode", "rest_reduce_deduct_minutes",
        "rest_reduce_full_minutes", "rest_fixed_segments", "rest_deduct_scope",
        "rest_when", "rest_deduct_mode", "show_month_accumulate",
        "max_minutes_per_week", "apply_max_defer_days", "apply_in_advance_days",
        "min_apply_hours", "carry_mode", "type_judge", "fixed_belong_mode",
        "belong_mode", "max_minutes_per_day", "step_minutes",
        "overlap_punch_required", "punch_window_end_min", "punch_window_start_min",
        "judge_mode", "scope_values", "scope_type",
    ):
        if name in cols:
            op.drop_column("overtime_rule", name)

    for t in ("attendance_exempt", "schedule_compliance", "exception_alert_rule",
              "attendance_period", "makeup_rule", "punch_method",
              "attendance_group", "work_calendar"):
        if t in _tables():
            op.drop_table(t)

    lc = _existing("leave_type")
    if "step_minutes" in lc:
        op.drop_column("leave_type", "step_minutes")
    if "min_minutes" in lc:
        op.drop_column("leave_type", "min_minutes")
    if "count_mode" in lc:
        op.drop_column("leave_type", "count_mode")