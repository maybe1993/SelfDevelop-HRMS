"""W18 考勤设置对标 iHR360 测试环境实测：8 组配置补列 + 综合工时/公出规则新表。

实测基线（2026-10-09 iHR360 测试环境模拟操作）：
- 工作日历：按周/按月/无固定 + 同步国家节假日（地区维度）+ 特殊日期对调
- 打卡方式：一个方案并行多方式（地点多点位/ WiFi/ 考勤机/ 自主签到），
  地点条目=名称+经纬度+半径；WiFi 条目=名称+MAC；拍照/外勤/时区在排班分组
- 排班分组：默认自动排班班次（近30天最排）/员工可选班次/一天多班次/拍照打卡/
  半径外打卡策略(外勤打卡|禁止打卡|需审批|需现场拍照|需人脸识别)/时区/
  适用范围(员工/职位/职级/部门/员工类型) + 或/且关系
- 补卡规则：适用范围(员工类型/部门/职级/职位/员工)+或且关系、允许补卡类型、
  补卡原因开启+原因列表（企业级统一维护）、归属排班日|自然日、申请提示展示窗口、
  每月N次从N号起算/每天N次、时限（过去N自然日|当前考勤月|次月N日前）、仅工作时间
- 考勤周期：创建后起止不可改（禁用重建）、员工类型/部门/职位+排除员工、
  锁定后进行中单据 作废|不处理、锁定限制、员工通知、员工确认
- 异常提醒：按提醒对象分组（员工/直属领导/部门负责人/排班专员），
  对象内多条规则：出勤异常|漏卡|排班遗忘、提醒日、提醒时间点、异常周期、启用
- 排班合规（排班规则）：修改窗口4式、每周/周期工时预警、周期加班上限禁止排班、
  连续两日班次重叠控制、万年历约束（休息日/法定节假日不可排休息班次）、
  变更通知员工本人/排班专员、排班审批开关
- 综合工时：按职位/员工（仅综合工时制）+或且、周期（月1/2/3...月12）、
  周期标准工时（固定/按排班）、生效月、入离转按自然日折算、
  超时结转（当前周期|上周期|前N周期结算、全部转薪资|全部转调休|限额拆分）、
  折算比例、不足工时（不处理|挂账N小时|调休抵扣|调休抵扣透支）、节假日工时归属
- 公出规则：出差/外出分 Tab；最小时长/步长/最大时长、区间含上下班需打卡、
  时长计算含休息日、前后相对时间/跨月申请限制
- 员工端设置：多规则+全局设置（显示字段/查看时效/查看权限/防作弊/快捷打卡）

本次迁移只落自有系统当前消费得上的字段；专用大功能（综合工时/公出规则）
建独立表承载配置，供后续报表与考勤引擎消费。
"""
from alembic import op
import sqlalchemy as sa

revision = "0016_w18_att_settings"
down_revision = "0015_w15_attendance_benchmark"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    """已上线的库可能缺/多列（迁移历史分叉），按需幂等。"""
    insp = sa.inspect(op.get_bind())
    if table not in set(insp.get_table_names()):
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


TS_DEFAULT = dict(server_default=sa.text("now()"), nullable=False)


def upgrade() -> None:
    tables = _existing_tables()
    cols = {t: _existing(t) for t in [
        "work_calendar", "punch_method", "attendance_group", "makeup_rule",
        "attendance_period", "exception_alert_rule", "schedule_compliance",
        "attendance_exempt",
    ] if t in tables}

    def add(table: str, col: str, ddl) -> None:
        """幂等加列：已存在跳过（历史环境可能有 W16 手工补列）。"""
        if col not in cols.get(table, set()):
            op.add_column(table, ddl)

    # ---------- work_calendar：同步节假日地区 ----------
    add("work_calendar", "holiday_region",
        sa.Column("holiday_region", sa.String(32), nullable=True,
                  comment="同步国家节假日地区，如 中国大陆"))

    # ---------- punch_method：多方式并行 + 条目化 ----------
    add("punch_method", "wifi_entries",
        sa.Column("wifi_entries", sa.Text(), nullable=True,
                  comment='WiFi条目 JSON [{"name":"办公WiFi","mac":"AA:BB:CC:DD:EE:FF"}]'))
    add("punch_method", "photo_required",
        sa.Column("photo_required", sa.Boolean(), nullable=False, server_default=sa.text("false"),
                  comment="拍照打卡"))

    # ---------- attendance_group：iHR360 排班分组核心行为字段 ----------
    add("attendance_group", "auto_default_shift_id",
        sa.Column("auto_default_shift_id", sa.Integer(), nullable=True,
                  comment="默认自动排班班次（近30天排得最多，不满足则取默认班次）"))
    add("attendance_group", "employee_can_choose_shift",
        sa.Column("employee_can_choose_shift", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="员工是否可选择班次"))
    add("attendance_group", "multi_shift_per_day",
        sa.Column("multi_shift_per_day", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="一天可多班次"))
    add("attendance_group", "photo_required",
        sa.Column("photo_required", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="拍照打卡"))
    add("attendance_group", "outside_policy",
        sa.Column("outside_policy", sa.String(16), nullable=False,
                  server_default="outing",
                  comment="地点半径外打卡：outing外勤打卡/forbid禁止打卡/approve需审批"))
    add("attendance_group", "outside_photo",
        sa.Column("outside_photo", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="半径外打卡需现场拍照"))
    add("attendance_group", "outside_face",
        sa.Column("outside_face", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="半径外打卡需人脸识别"))
    add("attendance_group", "timezone",
        sa.Column("timezone", sa.String(32), nullable=False,
                  server_default="UTC+8", comment="时区设置"))
    add("attendance_group", "scope_relation",
        sa.Column("scope_relation", sa.String(4), nullable=False,
                  server_default="or", comment="适用范围关系 or或/and且"))
    add("attendance_group", "position_ids",
        sa.Column("position_ids", sa.Text(), nullable=True,
                  comment="适用职位 JSON 数组（与 scope_type 并存，多类别时用）"))

    # ---------- makeup_rule：iHR360 补卡规则补列 ----------
    add("makeup_rule", "monthly_limit_start_day",
        sa.Column("monthly_limit_start_day", sa.Integer(), nullable=True,
                  comment="每月次数从 N 号起算（空=1号）"))
    add("makeup_rule", "allowed_types",
        sa.Column("allowed_types", sa.String(64), nullable=True,
                  comment="允许补卡类型，逗号分隔：缺卡/迟到/早退；空=不限"))
    add("makeup_rule", "deadline_mode",
        sa.Column("deadline_mode", sa.String(16), nullable=False,
                  server_default="natural_days",
                  comment="补卡时限：natural_days过去N自然日/current_month当前考勤月/next_month_n_day次月N日前"))
    add("makeup_rule", "next_month_deadline_day",
        sa.Column("next_month_deadline_day", sa.Integer(), nullable=True,
                  comment="deadline_mode=next_month_n_day 时的 N 日"))
    add("makeup_rule", "hint_mode",
        sa.Column("hint_mode", sa.String(16), nullable=False,
                  server_default="none",
                  comment="补卡申请提示：none不展示/recent_days展示当天及以前N天/whole_month考勤月"))
    add("makeup_rule", "hint_recent_days",
        sa.Column("hint_recent_days", sa.Integer(), nullable=True,
                  comment="hint_mode=recent_days 的 N 天"))

    # ---------- attendance_period：iHR360 考勤周期补列 ----------
    add("attendance_period", "exclude_employee_ids",
        sa.Column("exclude_employee_ids", sa.Text(), nullable=True,
                  comment="排除员工 JSON 数组（适用范围之外再排除）"))
    add("attendance_period", "pending_doc_action",
        sa.Column("pending_doc_action", sa.String(8), nullable=False,
                  server_default="keep", comment="锁定后进行中单据：void作废/keep不处理"))
    add("attendance_period", "notify_employee",
        sa.Column("notify_employee", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="锁定月报是否给员工发送通知"))
    add("attendance_period", "locked",
        sa.Column("locked", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="当前周期是否已锁定（运行态）"))

    # ---------- exception_alert_rule：对象内多规则（提醒类型/时间/异常周期） ----------
    add("exception_alert_rule", "alert_type",
        sa.Column("alert_type", sa.String(16), nullable=False,
                  server_default="attendance",
                  comment="提醒类型：attendance出勤异常/missed_punch漏卡/schedule_forget排班遗忘"))
    add("exception_alert_rule", "alert_time",
        sa.Column("alert_time", sa.String(8), nullable=True,
                  comment="提醒时间点 HH:MM（空=当天考勤完成后）"))

    # ---------- schedule_compliance：排班规则补列 ----------
    add("schedule_compliance", "no_overlap_consecutive_days",
        sa.Column("no_overlap_consecutive_days", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"),
                  comment="连续两天班次时间不可重叠（至少大于1分钟）"))
    add("schedule_compliance", "rest_day_no_rest_shift",
        sa.Column("rest_day_no_rest_shift", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"),
                  comment="万年历休息日不可排休息班次"))
    add("schedule_compliance", "holiday_no_rest_shift",
        sa.Column("holiday_no_rest_shift", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"),
                  comment="万年历法定节假日不可排休息班次"))
    add("schedule_compliance", "ot_day_rest_only",
        sa.Column("ot_day_rest_only", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"),
                  comment="有归属时间在当天的加班申请的当天只能排休"))
    add("schedule_compliance", "approval_enabled",
        sa.Column("approval_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"), comment="排班审批开启"))

    # ---------- attendance_exempt：豁免打卡记录展示控制 ----------
    add("attendance_exempt", "no_punch_display",
        sa.Column("no_punch_display", sa.Boolean(), nullable=False,
                  server_default=sa.text("true"),
                  comment="考勤豁免人员不展示打卡记录"))

    # ---------- 综合工时规则（新表） ----------
    if "comprehensive_hours_rule" not in tables:
        op.create_table(
            "comprehensive_hours_rule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, comment="规则名称"),
            sa.Column("scope_type", sa.String(16), nullable=False, server_default="position",
                      comment="position职位/employee员工"),
            sa.Column("scope_values", sa.Text(), nullable=True,
                      comment="适用对象 JSON 数组（仅综合工时制的职位/员工）"),
            sa.Column("scope_relation", sa.String(4), nullable=False, server_default="or",
                      comment="适用范围关系 or/and"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("cycle_months", sa.Integer(), nullable=False, server_default="1",
                      comment="综合工时周期（月）：1/2/3/6/12"),
            sa.Column("standard_hours_mode", sa.String(16), nullable=False, server_default="fixed",
                      comment="周期标准工时：fixed固定/shift按排班"),
            sa.Column("standard_hours", sa.Numeric(7, 1), nullable=True,
                      comment="固定标准工时（小时）"),
            sa.Column("effective_month", sa.String(7), nullable=True,
                      comment="生效月 YYYY-MM"),
            sa.Column("prorate_mode", sa.String(16), nullable=False, server_default="natural_day",
                      comment="入离职/调转折算：natural_day按自然日"),
            sa.Column("settle_mode", sa.String(16), nullable=False, server_default="current",
                      comment="转薪资结算周期：current当前周期/previous上周期/before_n前N周期"),
            sa.Column("settle_n", sa.Integer(), nullable=True, comment="settle_mode=before_n 的 N"),
            sa.Column("overtime_out_mode", sa.String(16), nullable=False, server_default="to_salary",
                      comment="累计超时工时：to_salary全部转薪资/to_comp全部转调休/split限额拆分"),
            sa.Column("split_salary_hours", sa.Numeric(6, 1), nullable=True,
                      comment="split：限最多 N 小时优先转薪资"),
            sa.Column("split_comp_hours", sa.Numeric(6, 1), nullable=True,
                      comment="split：限最多 N 小时转调休，剩余结转下周期"),
            sa.Column("day_hours_ratio", sa.Numeric(4, 1), nullable=True,
                      comment="折算比例：一天折算为 N 小时"),
            sa.Column("under_hours_mode", sa.String(16), nullable=False, server_default="ignore",
                      comment="不足工时：ignore不处理/defer挂账/comp_offset调休抵扣/comp_offset_overdraft透支"),
            sa.Column("defer_max_hours", sa.Numeric(6, 1), nullable=True,
                      comment="defer：最多可挂账小时"),
            sa.Column("holiday_hours_mode", sa.String(16), nullable=False, server_default="natural_day",
                      comment="节假日工时归属：natural_day按自然日拆分/schedule_day归属于排班日"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="综合工时制规则（W18 对标 iHR360 综合工时）",
        )

    # ---------- 公出规则：出差/外出（新表） ----------
    if "outing_rule" not in tables:
        op.create_table(
            "outing_rule",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, comment="规则名称"),
            sa.Column("kind", sa.String(8), nullable=False, comment="trip出差/outing外出"),
            sa.Column("scope_type", sa.String(16), nullable=False, server_default="all",
                      comment="all全体/employee/position/department"),
            sa.Column("scope_values", sa.Text(), nullable=True, comment="适用对象 JSON 数组"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("min_minutes", sa.Integer(), nullable=True, comment="最小时长（分钟）"),
            sa.Column("step_minutes", sa.Integer(), nullable=True, comment="步长（分钟）"),
            sa.Column("max_minutes", sa.Integer(), nullable=True, comment="最大时长（分钟）"),
            sa.Column("punch_required", sa.Boolean(), nullable=False, server_default=sa.text("false"),
                      comment="申请区间包含上班/下班时需打卡"),
            sa.Column("count_rest_days", sa.Boolean(), nullable=False, server_default=sa.text("false"),
                      comment="时长计算包含休息日"),
            sa.Column("created_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            sa.Column("updated_at", sa.DateTime(timezone=True), **TS_DEFAULT),
            comment="公出规则：出差/外出（W18 对标 iHR360 公出规则）",
        )


def downgrade() -> None:
    tables = _existing_tables()
    if "outing_rule" in tables:
        op.drop_table("outing_rule")
    if "comprehensive_hours_rule" in tables:
        op.drop_table("comprehensive_hours_rule")
    for col, table in [
        ("no_punch_display", "attendance_exempt"),
        ("approval_enabled", "schedule_compliance"),
        ("ot_day_rest_only", "schedule_compliance"),
        ("holiday_no_rest_shift", "schedule_compliance"),
        ("rest_day_no_rest_shift", "schedule_compliance"),
        ("no_overlap_consecutive_days", "schedule_compliance"),
        ("alert_time", "exception_alert_rule"),
        ("alert_type", "exception_alert_rule"),
        ("locked", "attendance_period"),
        ("notify_employee", "attendance_period"),
        ("pending_doc_action", "attendance_period"),
        ("exclude_employee_ids", "attendance_period"),
        ("hint_recent_days", "makeup_rule"),
        ("hint_mode", "makeup_rule"),
        ("next_month_deadline_day", "makeup_rule"),
        ("deadline_mode", "makeup_rule"),
        ("allowed_types", "makeup_rule"),
        ("monthly_limit_start_day", "makeup_rule"),
        ("position_ids", "attendance_group"),
        ("scope_relation", "attendance_group"),
        ("timezone", "attendance_group"),
        ("outside_face", "attendance_group"),
        ("outside_photo", "attendance_group"),
        ("outside_policy", "attendance_group"),
        ("photo_required", "attendance_group"),
        ("multi_shift_per_day", "attendance_group"),
        ("employee_can_choose_shift", "attendance_group"),
        ("auto_default_shift_id", "attendance_group"),
        ("photo_required", "punch_method"),
        ("wifi_entries", "punch_method"),
        ("holiday_region", "work_calendar"),
    ]:
        if col in _existing(table):
            op.drop_column(table, col)
