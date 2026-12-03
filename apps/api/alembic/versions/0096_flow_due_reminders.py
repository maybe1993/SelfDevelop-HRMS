"""按实际审批待办计划和记录超时提醒。"""
from alembic import op
import sqlalchemy as sa

revision = '0096_flow_due_reminders'
down_revision = '0095_schedule_export_permission'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('flow_node_instance', sa.Column('due_reminder', sa.JSON(none_as_null=True)))
    op.add_column('flow_node_instance', sa.Column('due_reminder_at', sa.DateTime(timezone=True)))
    op.add_column('flow_node_instance', sa.Column('due_reminders_sent', sa.Integer(), nullable=False, server_default='0'))
    op.create_check_constraint('flow_due_reminders_sent_nonnegative', 'flow_node_instance', 'due_reminders_sent >= 0')
    op.create_index('ix_flow_due_pending', 'flow_node_instance', ['due_reminder_at', 'instance_id'],
                    postgresql_where=sa.text("status = 'pending' AND due_reminder_at IS NOT NULL"))
    op.add_column('flow_cc', sa.Column('reminder_task_id', sa.BigInteger()))
    op.create_foreign_key('fk_flow_cc_reminder_task', 'flow_cc', 'flow_node_instance',
                          ['reminder_task_id'], ['id'], ondelete='CASCADE')
    op.create_check_constraint('flow_due_receipt_round', 'flow_cc', 'reminder_task_id IS NULL OR dispatch_round > 0 AND dispatch_round IS NOT NULL')
    op.create_unique_constraint('uq_flow_cc_reminder_task_round', 'flow_cc', ['reminder_task_id', 'dispatch_round'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM flow_cc WHERE reminder_task_id IS NOT NULL)')):
        raise RuntimeError('已有审批超时提醒。请先保留通知记录，再使用升级前备份恢复。')
    op.drop_constraint('uq_flow_cc_reminder_task_round', 'flow_cc', type_='unique')
    op.drop_constraint('flow_due_receipt_round', 'flow_cc', type_='check')
    op.drop_constraint('fk_flow_cc_reminder_task', 'flow_cc', type_='foreignkey')
    op.drop_column('flow_cc', 'reminder_task_id')
    op.drop_index('ix_flow_due_pending', table_name='flow_node_instance')
    op.drop_constraint('flow_due_reminders_sent_nonnegative', 'flow_node_instance', type_='check')
    for column in ('due_reminders_sent', 'due_reminder_at', 'due_reminder'):
        op.drop_column('flow_node_instance', column)
