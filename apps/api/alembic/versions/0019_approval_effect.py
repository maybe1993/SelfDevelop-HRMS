"""审批生效凭据；不补写历史已通过申请。"""
from alembic import op
import sqlalchemy as sa
revision = '0019_approval_effect'
down_revision = '0018_import_request_hash'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('approval_business_effect',
        sa.Column('instance_id', sa.BigInteger(), sa.ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('source_id', sa.String(36), nullable=False, unique=True),
        sa.Column('leave_record_id', sa.Integer(), sa.ForeignKey('leave_record.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))

def downgrade():
    op.drop_table('approval_business_effect')
