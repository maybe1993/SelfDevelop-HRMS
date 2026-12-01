"""新增首份月薪合同依据的经办记录，旧档案不补写。"""
from alembic import op
import sqlalchemy as sa

revision = '0068_salary_contract_basis'
down_revision = '0067_payroll_salary_rate_basis'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('salary_contract_basis',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('profile_id',sa.Integer(),sa.ForeignKey('salary_profile.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('version',sa.Integer(),nullable=False),
        sa.Column('source_kind',sa.String(12),nullable=False),
        sa.Column('contract_id',sa.Integer(),sa.ForeignKey('contract.id',ondelete='RESTRICT'),nullable=True),
        sa.Column('contract_version',sa.String(64),nullable=True),
        sa.Column('contract_snapshot',sa.JSON(),nullable=True),
        sa.Column('archive_no',sa.String(128),nullable=True),sa.Column('clause_location',sa.String(240),nullable=True),
        sa.Column('agreed_monthly_salary',sa.Numeric(14,2),nullable=False),sa.Column('profile_monthly_salary',sa.Numeric(14,2),nullable=False),
        sa.Column('verified_by',sa.Integer(),sa.ForeignKey('app_user.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('verified_by_name',sa.String(128),nullable=False),
        sa.Column('verified_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.UniqueConstraint('profile_id','version',name='uq_salary_contract_basis_profile_version'),
        sa.CheckConstraint('version > 0',name='positive_version'),
        sa.CheckConstraint('agreed_monthly_salary >= 0 AND profile_monthly_salary >= 0',name='nonnegative_amount'),
        sa.CheckConstraint("(source_kind='system' AND contract_id IS NOT NULL AND contract_version IS NOT NULL AND archive_no IS NULL)"
                           " OR (source_kind='paper' AND contract_id IS NULL AND contract_version IS NULL AND archive_no IS NOT NULL)",name='source_choice'))


def downgrade():
    raise RuntimeError('合同依据核对记录须保留，请使用已核对的备份恢复。')
