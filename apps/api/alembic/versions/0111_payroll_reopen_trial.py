"""保存逐人工资重开登记的试算草稿及历史依据。"""
from alembic import op
import sqlalchemy as sa


revision = '0111_payroll_reopen_trial'
down_revision = '0110_payroll_reopen_request'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'payroll_reopen_trial',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('revision_id', sa.Integer(), sa.ForeignKey('payroll_reopen_revision.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('calculation_ref', sa.String(64), nullable=False),
        sa.Column('snapshot', sa.JSON(none_as_null=True), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), nullable=False),
        sa.Column('actor_login', sa.String(64), nullable=False),
        sa.Column('request_key', sa.String(160), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('revision_id', 'actor_user_id', 'request_key', name='uq_payroll_reopen_trial_actor_request'),
        sa.CheckConstraint("calculation_ref ~ '^[0-9a-f]{64}$'",
                           name=op.f('ck_payroll_reopen_trial_calculation_ref_format')),
        sa.CheckConstraint("json_typeof(snapshot) = 'object'", name=op.f('ck_payroll_reopen_trial_snapshot_object')),
        sa.CheckConstraint("btrim(request_key) <> ''", name=op.f('ck_payroll_reopen_trial_nonempty_request')),
    )


def downgrade():
    # 先锁表，避免在检查完成后、删除前插入需要保留的新草稿。
    op.execute('LOCK TABLE payroll_reopen_trial IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM payroll_reopen_trial)')):
        raise RuntimeError('已有工资重开试算草稿，请先保留现有资料，不能直接降级删除。')
    op.drop_table('payroll_reopen_trial')
