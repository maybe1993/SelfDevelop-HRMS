"""可信加班审批来源；历史不补凭据或回填。"""
from alembic import op
import sqlalchemy as sa
revision='0026_overtime_source'
down_revision='0025_overtime_execution'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('overtime_approval_effect',
        sa.Column('instance_id',sa.BigInteger(),sa.ForeignKey('flow_instance.id',ondelete='RESTRICT'),primary_key=True),
        sa.Column('source_id',sa.String(36),nullable=False,unique=True),
        sa.Column('special_record_id',sa.Integer(),sa.ForeignKey('attendance_special.id',ondelete='RESTRICT'),nullable=False,unique=True),
        sa.Column('payload_hash',sa.String(64),nullable=False),sa.Column('detail',sa.JSON(),nullable=False),
        sa.Column('cancelled_by',sa.Integer(),nullable=True),sa.Column('cancelled_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('cancel_reason',sa.String(300),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False))
    op.alter_column('attendance_change','leave_record_id',nullable=True)
    op.add_column('attendance_change',sa.Column('special_record_id',sa.Integer(),sa.ForeignKey('attendance_special.id',ondelete='RESTRICT'),nullable=True))
    op.create_check_constraint(op.f('ck_attendance_change_source_exactly_one'),'attendance_change','(leave_record_id IS NOT NULL AND special_record_id IS NULL) OR (leave_record_id IS NULL AND special_record_id IS NOT NULL)')

def downgrade():
    op.drop_constraint(op.f('ck_attendance_change_source_exactly_one'),'attendance_change',type_='check')
    op.drop_column('attendance_change','special_record_id')
    op.alter_column('attendance_change','leave_record_id',nullable=False)
    op.drop_table('overtime_approval_effect')
