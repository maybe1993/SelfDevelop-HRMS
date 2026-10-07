"""W14 用户反馈 11 项整改：考勤班次/审批/权限/培训考试。

1. training_plan.max_exam_attempts（反馈⑩）：管理员可设置考试允许次数，0=不限。
2. exam_paper.source（反馈⑧）：manual 手动固定试卷 / random 随机组卷；
   两者都可编辑（题单替换），来源只作标识。
3. overtime_rule.max_minutes_per_month（反馈④ 加班规则完善）：
   每人每月加班时长上限（分钟），0=不限制；用于合规校验与月报截断提示。
"""
from alembic import op
import sqlalchemy as sa

revision = "0014_w14_feedback"
down_revision = "0013_w13_feedback"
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
    # ---- 反馈⑩：考试允许次数 ----
    cols = _existing("training_plan")
    if "max_exam_attempts" not in cols:
        op.add_column(
            "training_plan",
            sa.Column("max_exam_attempts", sa.Integer(), nullable=False, server_default="1",
                      comment="允许考试次数，0=不限（W14 反馈⑩）"),
        )

    # ---- 反馈⑧：试卷来源（manual 手动 / random 随机） ----
    cols = _existing("exam_paper")
    if "source" not in cols:
        op.add_column(
            "exam_paper",
            sa.Column("source", sa.String(16), nullable=False, server_default="random",
                      comment="manual手动创建/random随机组卷（W14 反馈⑧）"),
        )

    # ---- 反馈④：加班月上限 ----
    cols = _existing("overtime_rule")
    if "max_minutes_per_month" not in cols:
        op.add_column(
            "overtime_rule",
            sa.Column("max_minutes_per_month", sa.Integer(), nullable=False, server_default="0",
                      comment="每人每月加班时长上限（分钟），0=不限（劳动法建议 36h=2160 分）"),
        )

    # ---- 反馈⑨：存量判断题答案规范化（A→对 / B→错 统一为 true/false） ----
    if "exam_question" in _tables():
        op.execute(
            "UPDATE exam_question SET answer = 'true' "
            "WHERE question_type = 'true_false' AND upper(answer) IN ('A', 'T', 'TRUE', 'Y', 'YES', '对', '正确')"
        )
        op.execute(
            "UPDATE exam_question SET answer = 'false' "
            "WHERE question_type = 'true_false' AND upper(answer) IN ('B', 'F', 'FALSE', 'N', 'NO', '错', '错误')"
        )


def downgrade() -> None:
    cols = _existing("overtime_rule")
    if "max_minutes_per_month" in cols:
        op.drop_column("overtime_rule", "max_minutes_per_month")
    cols = _existing("exam_paper")
    if "source" in cols:
        op.drop_column("exam_paper", "source")
    cols = _existing("training_plan")
    if "max_exam_attempts" in cols:
        op.drop_column("training_plan", "max_exam_attempts")
