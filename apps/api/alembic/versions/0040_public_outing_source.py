"""外出、出差可信批准来源；不补写历史，不改变考勤计时。"""
from alembic import op
import sqlalchemy as sa
revision='0040_public_outing_source'
down_revision='0039_overtime_cap'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('public_outing_approval_effect',
        sa.Column('instance_id',sa.BigInteger(),sa.ForeignKey('flow_instance.id',ondelete='RESTRICT'),primary_key=True),
        sa.Column('source_id',sa.String(36),nullable=False,unique=True),
        sa.Column('special_record_id',sa.Integer(),sa.ForeignKey('attendance_special.id',ondelete='RESTRICT'),nullable=False,unique=True),
        sa.Column('payload_hash',sa.String(64),nullable=False),sa.Column('detail',sa.JSON(),nullable=False),
        sa.Column('cancelled_by',sa.Integer(),nullable=True),sa.Column('cancelled_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('cancel_reason',sa.String(300),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False))

def downgrade():
    raise RuntimeError('公出批准凭据需要保留审计记录，请先核对兼容性，不能直接降级')
