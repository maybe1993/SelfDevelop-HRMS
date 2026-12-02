"""未指定部门负责人的审批由有权的管理员办理，记录加签顺序。"""
from alembic import op
import sqlalchemy as sa

revision = '0078_admin_approval_handling'
down_revision = '0077_department_leader'
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column('flow_node_instance', 'assignee_id', existing_type=sa.Integer(), nullable=True)
    op.add_column('flow_node_instance', sa.Column('handling_plan', sa.JSON(), nullable=True))


def downgrade():
    cx = op.get_bind()
    if cx.scalar(sa.text('SELECT EXISTS (SELECT 1 FROM flow_node_instance WHERE assignee_id IS NULL OR handling_plan IS NOT NULL)')):
        raise RuntimeError('已有管理员办理或加签记录，请使用升级前备份恢复，以保留完整审批历史。')
    op.drop_column('flow_node_instance', 'handling_plan')
    op.alter_column('flow_node_instance', 'assignee_id', existing_type=sa.Integer(), nullable=False)
