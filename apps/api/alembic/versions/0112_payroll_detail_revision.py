"""保留逐人工资版本，并为已有批次登记当前明细。"""

from alembic import op
import sqlalchemy as sa


revision = "0112_payroll_detail_revision"
down_revision = "0111_payroll_reopen_trial"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("payroll_detail", sa.Column("revision_no", sa.Integer(), nullable=False, server_default="1"))
    op.create_unique_constraint("uq_payroll_detail_task_emp_revision", "payroll_detail",
                                ["task_id", "employee_id", "revision_no"])
    op.create_unique_constraint("uq_payroll_detail_task_emp_identity", "payroll_detail",
                                ["task_id", "employee_id", "id"])
    op.create_check_constraint(op.f("ck_payroll_detail_valid_revision"), "payroll_detail",
                               "revision_no >= 1 AND (revision_no = 1 OR "
                               "(original_detail_id IS NOT NULL AND original_detail_id <> id))")
    op.create_table(
        "payroll_current_detail",
        sa.Column("task_id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), primary_key=True),
        sa.Column("detail_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "employee_id", "detail_id"],
            ["payroll_detail.task_id", "payroll_detail.employee_id", "payroll_detail.id"],
            name="fk_payroll_current_detail_owner", ondelete="CASCADE",
        ),
    )
    op.execute(
        "INSERT INTO payroll_current_detail (task_id, employee_id, detail_id) "
        "SELECT task_id, employee_id, id FROM payroll_detail"
    )
    op.execute("""
        CREATE FUNCTION register_initial_payroll_detail() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO payroll_current_detail (task_id, employee_id, detail_id)
            VALUES (NEW.task_id, NEW.employee_id, NEW.id);
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER register_initial_payroll_detail
        AFTER INSERT ON payroll_detail FOR EACH ROW WHEN (NEW.revision_no = 1)
        EXECUTE FUNCTION register_initial_payroll_detail()
    """)
    op.drop_constraint("uq_payroll_detail_task_emp", "payroll_detail", type_="unique")


def downgrade():
    op.execute("LOCK TABLE payroll_detail IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM payroll_detail WHERE revision_no > 1)")):
        raise RuntimeError("已有新版本的工资明细，请先保留全部工资版本，不能直接降级。")
    op.create_unique_constraint("uq_payroll_detail_task_emp", "payroll_detail", ["task_id", "employee_id"])
    op.execute("DROP TRIGGER register_initial_payroll_detail ON payroll_detail")
    op.execute("DROP FUNCTION register_initial_payroll_detail()")
    op.drop_table("payroll_current_detail")
    op.drop_constraint(op.f("ck_payroll_detail_valid_revision"), "payroll_detail", type_="check")
    op.drop_constraint("uq_payroll_detail_task_emp_identity", "payroll_detail", type_="unique")
    op.drop_constraint("uq_payroll_detail_task_emp_revision", "payroll_detail", type_="unique")
    op.drop_column("payroll_detail", "revision_no")
