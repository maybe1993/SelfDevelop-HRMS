"""按员工、实际工作部门和公司保存计件单价。"""
import sqlalchemy as sa
from alembic import op

revision = '0100_piecework_prices'
down_revision = '0099_password_policy'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_piecework_price',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('project', sa.String(100), nullable=False),
        sa.Column('unit', sa.String(20), nullable=False),
        sa.Column('effective_period', sa.String(7), nullable=False),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT')),
        sa.Column('department_id', sa.Integer, sa.ForeignKey('department.id', ondelete='RESTRICT')),
        sa.Column('unit_price', sa.Numeric(18, 4), nullable=False),
        sa.Column('created_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('employee_id IS NULL OR department_id IS NULL', name='piecework_price_scope'),
        sa.CheckConstraint('unit_price >= 0', name='piecework_price_nonnegative'))
    op.create_index('ix_piecework_price_lookup', 'payroll_piecework_price',
                    ['project', 'unit', 'employee_id', 'department_id', 'effective_period', 'id'])
    op.execute("INSERT INTO permission (code,name,module) VALUES "
               "('payroll:piecework_price_manage','设置计件单价','payroll') ON CONFLICT (code) DO NOTHING")


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM payroll_piecework_price)')):
        raise RuntimeError('已有计件单价记录，请使用升级前的备份恢复。')
    op.execute("DELETE FROM permission WHERE code='payroll:piecework_price_manage'")
    op.drop_table('payroll_piecework_price')
