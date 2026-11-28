"""工资个税参数、员工核对版本与计算依据；旧工资和累计不补写。"""
from alembic import op
import sqlalchemy as sa
revision='0047_payroll_tax_basis'
down_revision='0046_exempt_daily_basis'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('payroll_detail',sa.Column('tax_snapshot',sa.JSON(),nullable=True))
    op.add_column('tax_ledger',sa.Column('cumulative_tax_free',sa.Numeric(18,4),nullable=True))
    op.add_column('tax_ledger',sa.Column('tax_basis',sa.JSON(),nullable=True))
    op.create_table('payroll_tax_policy',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('name',sa.String(100),nullable=False),sa.Column('effective_from',sa.Date(),nullable=False),
        sa.Column('parameters',sa.JSON(),nullable=False),sa.Column('source',sa.String(500),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False))
    op.create_table('payroll_tax_input',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('employee_id',sa.Integer(),sa.ForeignKey('employee.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('period',sa.String(7),nullable=False),sa.Column('version',sa.Integer(),nullable=False),
        sa.Column('policy_id',sa.Integer(),sa.ForeignKey('payroll_tax_policy.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('parameters',sa.JSON(),nullable=False),sa.Column('reason',sa.String(500),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint('employee_id','period','version',name='uq_payroll_tax_input_version'))


def downgrade():
    raise RuntimeError('个税核对版本、累计和工资依据需要保留，请先核对兼容回退方案')
