"""请假影响范围、考勤依据与工资引用；历史不补写。"""
from alembic import op
import sqlalchemy as sa
revision='0022_attendance_basis'
down_revision='0021_quota_review'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('attendance_change',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('employee_id',sa.Integer(),sa.ForeignKey('employee.id',ondelete='CASCADE'),nullable=False),
        sa.Column('start_date',sa.Date(),nullable=False),sa.Column('end_date',sa.Date(),nullable=False),
        sa.Column('leave_record_id',sa.Integer(),sa.ForeignKey('leave_record.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False))
    op.create_index('ix_attendance_change_employee_id','attendance_change',['employee_id'])
    op.add_column('daily_attendance',sa.Column('basis_event_id',sa.Integer(),nullable=True))
    op.add_column('payroll_detail',sa.Column('attendance_snapshot',sa.JSON(),nullable=True))


def downgrade():
    op.drop_column('payroll_detail','attendance_snapshot')
    op.drop_column('daily_attendance','basis_event_id')
    op.drop_table('attendance_change')
