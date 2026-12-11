"""从已有工资明细补记逐人员工工资月的试算事实。"""

from alembic import op
import sqlalchemy as sa


revision = '0106_payroll_month_start'
down_revision = '0105_payroll_day_count'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'payroll_month_start',
        sa.Column('employee_id', sa.Integer(), nullable=False),
        sa.Column('period', sa.String(7), nullable=False),
        sa.PrimaryKeyConstraint('employee_id', 'period', name='pk_payroll_month_start'),
        sa.ForeignKeyConstraint(['employee_id'], ['employee.id'],
                                name='fk_payroll_month_start_employee_id_employee', ondelete='CASCADE'),
        sa.CheckConstraint(
            "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$' AND left(period, 4) <> '0000'",
            name=op.f('ck_payroll_month_start_valid_period'),
        ),
    )
    # 只认有员工明细且能辨认工资月份的旧记录。空任务无法证明任何个人已经试算。
    op.execute(sa.text(
        "INSERT INTO payroll_month_start (employee_id, period) "
        "SELECT DISTINCT employee_id, period FROM payroll_detail "
        "WHERE period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$' AND left(period, 4) <> '0000'"
    ))


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM payroll_month_start AS started "
        "WHERE NOT EXISTS (SELECT 1 FROM payroll_detail AS detail "
        "WHERE detail.employee_id = started.employee_id AND detail.period = started.period))"
    )):
        raise RuntimeError('仍有试算记录需要保留，旧版无法保留这些记录。请使用升级前的备份恢复。')
    op.drop_table('payroll_month_start')
