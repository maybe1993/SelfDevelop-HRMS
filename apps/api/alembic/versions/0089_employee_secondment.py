"""借调的按日部门归属及草稿工资分段核对。"""
from alembic import op
import sqlalchemy as sa


revision = '0089_employee_secondment'
down_revision = '0088_training_learning'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'employee_secondment',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('home_department_id', sa.Integer, sa.ForeignKey('department.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('host_department_id', sa.Integer, sa.ForeignKey('department.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('start_date', sa.Date, nullable=False),
        sa.Column('end_date', sa.Date, nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('created_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('cancelled_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT')),
        sa.Column('cancelled_at', sa.DateTime(timezone=True)),
        sa.Column('cancel_reason', sa.String(300)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('end_date >= start_date', name='ck_secondment_date_order'),
        sa.CheckConstraint('home_department_id != host_department_id', name='ck_secondment_distinct_departments'),
    )
    op.create_index('ix_secondment_employee_dates', 'employee_secondment', ['employee_id', 'start_date', 'end_date'])
    op.create_index('ix_secondment_host_dates', 'employee_secondment', ['host_department_id', 'start_date', 'end_date'])
    op.create_table(
        'secondment_payroll_allocation',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('payroll_detail_id', sa.Integer, sa.ForeignKey('payroll_detail.id', ondelete='CASCADE'),
                  nullable=False, unique=True),
        sa.Column('basis_digest', sa.String(64), nullable=False),
        sa.Column('allocations', sa.JSON, nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('recorded_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('secondment_payroll_allocation')
    op.drop_table('employee_secondment')
