"""为合同到期站内提醒登记设置、收件和角色权限。"""
from alembic import op
import sqlalchemy as sa

revision = '0080_contract_expiry_alert'
down_revision = '0079_flow_receipt'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('contract_reminder_setting',
        sa.Column('id', sa.Integer, primary_key=True, autoincrement=False),
        sa.Column('enabled', sa.Boolean, nullable=False), sa.Column('advance_days', sa.Integer, nullable=False),
        sa.Column('last_checked_on', sa.Date), sa.CheckConstraint('id = 1', name='single_setting'),
        sa.CheckConstraint('advance_days BETWEEN 1 AND 180', name='advance_days'))
    op.create_table('contract_reminder_event',
        sa.Column('contract_id', sa.Integer, sa.ForeignKey('contract.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('end_date', sa.Date, nullable=False), sa.Column('sent_on', sa.Date, nullable=False))
    op.create_table('contract_reminder',
        sa.Column('contract_id', sa.Integer, sa.ForeignKey('contract_reminder_event.contract_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.Integer, sa.ForeignKey('app_user.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('read_at', sa.DateTime(timezone=True)))
    op.create_index('ix_contract_reminder_user', 'contract_reminder', ['user_id'])
    op.execute("""INSERT INTO permission (code, name, module) VALUES
        ('employee:contract_alert_receive', '接收合同到期提醒', 'employee'),
        ('employee:contract_alert_manage', '设置合同到期提醒', 'employee') ON CONFLICT (code) DO NOTHING""")


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM contract_reminder_setting UNION ALL SELECT 1 FROM contract_reminder)')):
        raise RuntimeError('已有合同提醒设置或收件记录，请从升级前备份恢复。')
    op.execute("DELETE FROM permission WHERE code IN ('employee:contract_alert_receive','employee:contract_alert_manage')")
    op.drop_table('contract_reminder')
    op.drop_table('contract_reminder_event')
    op.drop_table('contract_reminder_setting')
