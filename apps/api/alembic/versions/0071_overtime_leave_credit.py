"""记录日报转入调休的每次增减，已有额度和申请保持原样。"""
from alembic import op
import sqlalchemy as sa

revision = '0071_overtime_leave_credit'
down_revision = '0070_leave_balance_settings'
branch_labels = None
depends_on = None


def upgrade():
    # 假别编码支持24个字符，批准后保留员工实际选择的完整编码。
    op.alter_column('leave_record', 'leave_type', existing_type=sa.String(16), type_=sa.String(24))

    op.create_table('overtime_leave_credit',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('work_date', sa.Date(), nullable=False),
        sa.Column('expires_on', sa.Date()),
        sa.Column('previous_id', sa.Integer(), sa.ForeignKey('overtime_leave_credit.id', ondelete='RESTRICT'), unique=True),
        sa.Column('quota_id', sa.Integer(), sa.ForeignKey('leave_quota.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('credited_minutes', sa.Numeric(16, 2), nullable=False),
        sa.Column('change_minutes', sa.Numeric(16, 2), nullable=False),
        sa.Column('overtime_basis', sa.JSON()),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('credited_minutes >= 0', name='credited_nonnegative'))
    op.create_index('ix_ot_leave_credit_employee_date', 'overtime_leave_credit', ['employee_id', 'work_date', 'id'])
    op.create_index('ix_overtime_leave_credit_quota_id', 'overtime_leave_credit', ['quota_id'])
    op.create_index('uq_ot_leave_credit_first', 'overtime_leave_credit', ['employee_id', 'work_date'],
                    unique=True, postgresql_where=sa.text('previous_id IS NULL'))


def downgrade():
    raise RuntimeError('调休转入和更正记录须保留，请使用已核对的备份恢复。')
