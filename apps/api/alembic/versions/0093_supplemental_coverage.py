"""按员工登记商业保险保障。"""
from alembic import op
import sqlalchemy as sa

revision = '0093_supplemental_coverage'
down_revision = '0092_training_course_files'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('supplemental_coverage',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('kind', sa.String(100), nullable=False),
        sa.Column('insurer', sa.String(150), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=False), sa.Column('end_date', sa.Date(), nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False),
        sa.Column('recorded_by', sa.Integer(), sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('employee_id', 'request_id', name='uq_supplemental_coverage_request'),
        sa.CheckConstraint('end_date >= start_date', name='supplemental_coverage_dates'))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM supplemental_coverage)')):
        raise RuntimeError('已有商业保险保障记录。请先保存资料，再用升级前的备份恢复。')
    op.drop_table('supplemental_coverage')
