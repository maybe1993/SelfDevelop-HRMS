"""离职待扣款核定历史；旧工资与来源不改写。"""
from alembic import op
import sqlalchemy as sa

revision = '0055_annual_balance_events'
down_revision = '0054_annual_opening_balance'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_annual_balance_event',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('anchor_id', sa.Integer(), sa.ForeignKey('payroll_annual_record.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('receipt_key', sa.String(64), nullable=True),
        sa.Column('effective_period', sa.String(7), nullable=False),
        sa.Column('event', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id', 'version', name='uq_annual_balance_version'),
        sa.UniqueConstraint('employee_id', 'request_key', name='uq_annual_balance_request'),
        sa.UniqueConstraint('employee_id', 'receipt_key', name='uq_annual_balance_receipt'),
        sa.CheckConstraint('version > 0', name='ck_annual_balance_version'))


def downgrade():
    raise RuntimeError('待扣款核定和归还记录须保留，请先核对兼容恢复方案')
