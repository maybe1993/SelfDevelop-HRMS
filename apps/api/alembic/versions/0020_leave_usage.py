"""请假预占与使用凭据；不补扣历史额度。"""
from alembic import op
import sqlalchemy as sa
revision='0020_leave_usage'
down_revision='0019_approval_effect'
branch_labels=None
depends_on=None

def upgrade():
    for col in ('granted_days','used_days'):
        op.alter_column('leave_quota',col,type_=sa.Numeric(12,6),existing_type=sa.Numeric(6,2))
    op.alter_column('leave_record','leave_days',type_=sa.Numeric(12,6),existing_type=sa.Numeric(6,2))
    op.add_column('leave_quota',sa.Column('reserved_days',sa.Numeric(12,6),nullable=False,server_default='0'))
    op.create_table('leave_usage',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('instance_id',sa.BigInteger(),sa.ForeignKey('flow_instance.id',ondelete='RESTRICT'),unique=True),
        sa.Column('leave_record_id',sa.Integer(),sa.ForeignKey('leave_record.id',ondelete='RESTRICT'),unique=True),
        sa.Column('employee_id',sa.Integer(),sa.ForeignKey('employee.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('leave_type',sa.String(24),nullable=False),
        sa.Column('state',sa.String(16),nullable=False),
        sa.Column('calculation',sa.JSON(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()))
    op.create_index('ix_leave_usage_employee_id','leave_usage',['employee_id'])

def downgrade():
    op.drop_table('leave_usage')
    op.drop_column('leave_quota','reserved_days')
    # 不缩小精度，避免回退时丢失已经核对的分钟折算结果。
