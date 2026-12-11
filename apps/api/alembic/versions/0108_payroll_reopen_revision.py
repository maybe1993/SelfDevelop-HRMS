"""新增逐人工资修订档案，保留原锁定明细。"""

from alembic import op
import sqlalchemy as sa


revision = '0108_payroll_reopen_revision'
down_revision = '0107_sick_leave_pay'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'payroll_reopen_revision',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('original_detail_id', sa.Integer(), nullable=False),
        sa.Column('replacement_detail_id', sa.Integer(), nullable=True),
        sa.Column('revision_no', sa.Integer(), nullable=False),
        sa.Column('review_status', sa.String(24), nullable=False, server_default='pending_review'),
        sa.Column('request_key', sa.String(160), nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), nullable=False),
        sa.Column('actor_login', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['original_detail_id'], ['payroll_detail.id'],
                                name='fk_payroll_reopen_original_detail', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['replacement_detail_id'], ['payroll_detail.id'],
                                name='fk_payroll_reopen_replacement_detail', ondelete='RESTRICT'),
        sa.UniqueConstraint('original_detail_id', name='uq_payroll_reopen_original_detail'),
        sa.UniqueConstraint('replacement_detail_id', name='uq_payroll_reopen_replacement_detail'),
        sa.UniqueConstraint('actor_user_id', 'request_key', name='uq_payroll_reopen_actor_request'),
        sa.CheckConstraint('revision_no >= 2', name=op.f('ck_payroll_reopen_revision_revision_number')),
        # 新版的人员、月份及版本归属校验接入之前，直接写入也不能关联新版。
        sa.CheckConstraint("review_status = 'pending_review' AND replacement_detail_id IS NULL",
                           name=op.f('ck_payroll_reopen_revision_pending_original_only')),
        sa.CheckConstraint("btrim(reason) <> '' AND btrim(request_key) <> ''",
                           name=op.f('ck_payroll_reopen_revision_nonempty_request')),
    )


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM payroll_reopen_revision)')):
        raise RuntimeError('已有工资修订档案，不能直接降级删除。请先核对并保留现有记录。')
    op.drop_table('payroll_reopen_revision')
