"""将工资锁定操作账号与锁定时间一起保存。历史工资不推测操作人。"""
import sqlalchemy as sa
from alembic import op

revision = '0098_payroll_lock_operator'
down_revision = '0097_payroll_bank_exports'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_task', sa.Column('locked_by_user_id', sa.Integer))
    op.add_column('payroll_task', sa.Column('locked_by_login', sa.String(64)))
    op.create_check_constraint('payroll_lock_operator_pair', 'payroll_task',
                               '(locked_by_user_id IS NULL) = (locked_by_login IS NULL) '
                               'AND (locked_by_user_id IS NULL OR locked_at IS NOT NULL)')


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM payroll_task WHERE locked_by_user_id IS NOT NULL)')):
        raise RuntimeError('已有工资锁定操作记录，请使用升级前的备份恢复。')
    op.drop_constraint('payroll_lock_operator_pair', 'payroll_task', type_='check')
    op.drop_column('payroll_task', 'locked_by_login')
    op.drop_column('payroll_task', 'locked_by_user_id')
