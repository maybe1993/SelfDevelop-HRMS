"""开放按人工资修订的专用权限，并留存取消记录。"""
from alembic import op
import sqlalchemy as sa


revision = '0110_payroll_reopen_request'
down_revision = '0109_sick_leave_payroll_review'
branch_labels = None
depends_on = None

TABLE = 'payroll_reopen_revision'


def upgrade():
    op.add_column(TABLE, sa.Column('cancelled_at', sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column('cancel_reason', sa.String(300)))
    op.add_column(TABLE, sa.Column('cancelled_by_user_id', sa.Integer()))
    op.add_column(TABLE, sa.Column('cancelled_by_login', sa.String(64)))
    op.drop_constraint(op.f('ck_payroll_reopen_revision_pending_original_only'), TABLE, type_='check')
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_registered_original_only'), TABLE,
        "review_status IN ('pending_review', 'cancelled') AND replacement_detail_id IS NULL")
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_cancel_audit'), TABLE,
        "(review_status = 'pending_review' AND cancelled_at IS NULL AND cancel_reason IS NULL "
        "AND cancelled_by_user_id IS NULL AND cancelled_by_login IS NULL) OR "
        "(review_status = 'cancelled' AND cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL "
        "AND btrim(cancel_reason) <> '' AND cancelled_by_user_id IS NOT NULL AND cancelled_by_login IS NOT NULL)")
    op.drop_constraint('uq_payroll_reopen_original_detail', TABLE, type_='unique')
    op.create_index('uq_payroll_reopen_active_original', TABLE, ['original_detail_id'], unique=True,
                    postgresql_where=sa.text("review_status = 'pending_review'"))
    op.execute("INSERT INTO permission (code,name,module) VALUES "
               "('payroll:reopen','办理工资重开','payroll') ON CONFLICT (code) DO NOTHING")


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM payroll_reopen_revision WHERE review_status <> 'pending_review') "
        "OR EXISTS (SELECT 1 FROM role_permission rp JOIN permission p ON p.id = rp.permission_id "
        "WHERE p.code = 'payroll:reopen')"
    )):
        raise RuntimeError('已有工资重开权限或取消记录，请使用升级前的备份恢复。')
    op.execute("DELETE FROM permission WHERE code = 'payroll:reopen'")
    op.drop_index('uq_payroll_reopen_active_original', table_name=TABLE)
    op.create_unique_constraint('uq_payroll_reopen_original_detail', TABLE, ['original_detail_id'])
    op.drop_constraint(op.f('ck_payroll_reopen_revision_cancel_audit'), TABLE, type_='check')
    op.drop_constraint(op.f('ck_payroll_reopen_revision_registered_original_only'), TABLE, type_='check')
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_pending_original_only'), TABLE,
        "review_status = 'pending_review' AND replacement_detail_id IS NULL")
    for column in ('cancelled_at', 'cancel_reason', 'cancelled_by_user_id', 'cancelled_by_login'):
        op.drop_column(TABLE, column)
