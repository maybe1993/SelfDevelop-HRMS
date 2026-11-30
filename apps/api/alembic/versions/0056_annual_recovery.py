"""年度多发款核定与实际收回历史，不重写原工资。"""
from alembic import op
import sqlalchemy as sa

revision = '0056_annual_recovery'
down_revision = '0055_annual_balance_events'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_annual_recovery',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('source_id', sa.String(128), nullable=False),
        sa.Column('registration', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id', 'version', name='uq_annual_recovery_version'),
        sa.UniqueConstraint('employee_id', 'request_key', name='uq_annual_recovery_request'),
        sa.CheckConstraint('version > 0', name='ck_annual_recovery_version'),
        sa.CheckConstraint('year BETWEEN 1900 AND 9998', name='ck_annual_recovery_year'))
    op.create_table('payroll_annual_recovery_event',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('registration_id', sa.Integer(), sa.ForeignKey('payroll_annual_recovery.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('receipt_key', sa.String(64), nullable=True),
        sa.Column('event', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('registration_id', 'version', name='uq_annual_recovery_event_version'),
        sa.UniqueConstraint('employee_id', 'request_key', name='uq_annual_recovery_event_request'),
        sa.UniqueConstraint('employee_id', 'receipt_key', name='uq_annual_recovery_event_receipt'),
        sa.CheckConstraint('version > 0', name='ck_annual_recovery_event_version'))


def downgrade():
    raise RuntimeError('年度收回历史须保留，请核对兼容恢复方案，不能删除记录')
