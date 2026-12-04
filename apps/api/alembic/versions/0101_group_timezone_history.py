"""只登记明确的生效排班日，不从现有分组倒推历史。"""
from alembic import op
import sqlalchemy as sa

revision = '0101_group_timezone_history'
down_revision = '0100_piecework_prices'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'attendance_group_timezone_history',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('group_id', sa.Integer, sa.ForeignKey('attendance_group.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('group_name', sa.String(64), nullable=False),
        sa.Column('timezone', sa.String(32), nullable=False),
        sa.Column('effective_date', sa.Date, nullable=False),
        sa.Column('scope_snapshot', sa.JSON(none_as_null=True), nullable=False),
        sa.Column('created_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('employee_id', 'effective_date', name='uq_attendance_group_timezone_employee_date'),
        sa.CheckConstraint("length(trim(timezone)) > 0", name='attendance_group_timezone_not_blank'),
    )


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM attendance_group_timezone_history)')):
        raise RuntimeError('已有时区生效记录，请保留原资料并使用升级前的备份恢复。')
    op.drop_table('attendance_group_timezone_history')
