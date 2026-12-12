"""重新锁定时保留原工资、所选草稿和实际操作人。"""
from alembic import op
import sqlalchemy as sa


revision = '0114_payroll_relock'
down_revision = '0113_payroll_tax_generation'
branch_labels = None
depends_on = None

TABLE = 'payroll_reopen_revision'
CANCEL = "(review_status = 'pending_review' AND cancelled_at IS NULL AND cancel_reason IS NULL " \
         "AND cancelled_by_user_id IS NULL AND cancelled_by_login IS NULL) OR " \
         "(review_status = 'cancelled' AND cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL " \
         "AND btrim(cancel_reason) <> '' AND cancelled_by_user_id IS NOT NULL AND cancelled_by_login IS NOT NULL)"
AUDIT = """(review_status IN ('pending_review','cancelled') AND replacement_detail_id IS NULL
            AND saved_trial_id IS NULL AND locked_at IS NULL AND locked_by_user_id IS NULL
            AND locked_by_login IS NULL AND lock_request_key IS NULL)
        OR (review_status = 'locked' AND replacement_detail_id IS NOT NULL
            AND original_detail_id <> replacement_detail_id AND saved_trial_id IS NOT NULL
            AND locked_at IS NOT NULL AND locked_by_user_id IS NOT NULL AND locked_by_login IS NOT NULL
            AND lock_request_key IS NOT NULL AND btrim(lock_request_key) <> '')"""


def upgrade():
    op.add_column(TABLE, sa.Column('saved_trial_id', sa.Integer()))
    op.add_column(TABLE, sa.Column('locked_at', sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column('locked_by_user_id', sa.Integer()))
    op.add_column(TABLE, sa.Column('locked_by_login', sa.String(64)))
    op.add_column(TABLE, sa.Column('lock_request_key', sa.String(160)))
    op.create_unique_constraint('uq_trial_revision_identity', 'payroll_reopen_trial', ['revision_id', 'id'])
    op.create_foreign_key('fk_relock_own_trial', TABLE, 'payroll_reopen_trial', ['id', 'saved_trial_id'],
                          ['revision_id', 'id'], deferrable=True, initially='DEFERRED')
    op.create_unique_constraint('uq_payroll_relock_actor_key', TABLE, ['locked_by_user_id', 'lock_request_key'])
    op.drop_constraint(op.f('ck_payroll_reopen_revision_registered_original_only'), TABLE, type_='check')
    op.drop_constraint(op.f('ck_payroll_reopen_revision_cancel_audit'), TABLE, type_='check')
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_lock_audit'), TABLE, AUDIT)
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_cancel_audit'), TABLE,
                               CANCEL.replace("= 'pending_review'", "IN ('pending_review','locked')"))


def downgrade():
    op.execute('LOCK TABLE payroll_reopen_revision IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM payroll_reopen_revision WHERE review_status='locked')")):
        raise RuntimeError('已有重新锁定的工资，请保留原工资和修订记录，不能直接降级。')
    op.drop_constraint(op.f('ck_payroll_reopen_revision_lock_audit'), TABLE, type_='check')
    op.drop_constraint(op.f('ck_payroll_reopen_revision_cancel_audit'), TABLE, type_='check')
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_registered_original_only'), TABLE,
        "review_status IN ('pending_review', 'cancelled') AND replacement_detail_id IS NULL")
    op.create_check_constraint(op.f('ck_payroll_reopen_revision_cancel_audit'), TABLE, CANCEL)
    op.drop_constraint('uq_payroll_relock_actor_key', TABLE, type_='unique')
    op.drop_constraint('fk_relock_own_trial', TABLE, type_='foreignkey')
    op.drop_constraint('uq_trial_revision_identity', 'payroll_reopen_trial', type_='unique')
    for name in ('saved_trial_id', 'locked_at', 'locked_by_user_id', 'locked_by_login', 'lock_request_key'):
        op.drop_column(TABLE, name)
