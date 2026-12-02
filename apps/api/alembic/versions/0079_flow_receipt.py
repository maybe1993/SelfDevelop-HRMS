"""按发出时的内容保存抄送，并防止同一办理轮次重复发送。"""
from alembic import op
import sqlalchemy as sa

revision = '0079_flow_receipt'
down_revision = '0078_admin_approval_handling'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('flow_cc', sa.Column('dispatch_round', sa.Integer(), nullable=True))
    op.add_column('flow_cc', sa.Column('content_snapshot', sa.JSON(none_as_null=True), nullable=True))
    op.create_unique_constraint('uq_flow_cc_delivery', 'flow_cc',
                                ['instance_id', 'node_key', 'receiver_id', 'dispatch_round'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM flow_cc WHERE dispatch_round IS NOT NULL)')):
        raise RuntimeError('已有新收件记录，请从升级前备份恢复，以保留发送时的抄送内容。')
    op.drop_constraint('uq_flow_cc_delivery', 'flow_cc', type_='unique')
    op.drop_column('flow_cc', 'content_snapshot')
    op.drop_column('flow_cc', 'dispatch_round')
