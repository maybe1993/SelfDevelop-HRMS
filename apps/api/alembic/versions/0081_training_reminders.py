"""给员工保存培训和考勤的站内提醒。"""
from alembic import op
import sqlalchemy as sa

revision = '0081_training_reminders'
down_revision = '0080_contract_expiry_alert'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'employee_reminder',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(40), nullable=False),
        sa.Column('source_key', sa.String(160), nullable=False),
        sa.Column('remind_on', sa.Date, nullable=False),
        sa.Column('message', sa.Text, nullable=False),
        sa.Column('read_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('employee_id', 'kind', 'source_key', name='uq_employee_reminder_source'),
    )
    op.create_index('ix_employee_reminder_inbox', 'employee_reminder', ['employee_id', 'id'])
    op.create_index('ix_training_plan_reminder_date', 'training_plan', ['training_date'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM employee_reminder)')):
        raise RuntimeError('已有员工提醒，请从升级前备份恢复。')
    op.drop_index('ix_training_plan_reminder_date', table_name='training_plan')
    op.drop_table('employee_reminder')
