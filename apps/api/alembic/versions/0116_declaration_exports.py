"""分别保留个税和社保申报导出记录。"""
from alembic import op
import sqlalchemy as sa

revision = '0116_declaration_exports'
down_revision = '0115_preserve_tax_history'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('payroll_declaration_export',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('period', sa.String(7), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('operator', sa.String(64), nullable=False),
        sa.Column('scope', sa.String(128), nullable=False),
        sa.Column('employee_count', sa.Integer(), nullable=False),
        sa.Column('detail_ids', sa.JSON(), nullable=False),
        sa.Column('file_sha256', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index('ix_declaration_actor_period', 'payroll_declaration_export',
                    ['created_by', 'kind', 'period', 'id'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT 1 FROM payroll_declaration_export LIMIT 1')):
        raise RuntimeError('已有申报资料导出记录，请保留记录并先核对恢复方案。')
    op.drop_table('payroll_declaration_export')
