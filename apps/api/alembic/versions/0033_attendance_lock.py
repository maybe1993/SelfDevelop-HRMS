"""按具体员工与日期锁定考勤，历史锁定标记保留。"""
from alembic import op
import sqlalchemy as sa

revision = '0033_attendance_lock'
down_revision = '0032_punch_selection'
branch_labels = None
depends_on = None


def upgrade():
    stamps = lambda: [
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]
    op.create_table('attendance_lock',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('end_date', sa.Date(), nullable=False),
        sa.Column('employee_ids', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False), *stamps())
    op.create_table('attendance_lock_event',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('lock_id', sa.Integer(), sa.ForeignKey('attendance_lock.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False), *stamps())


def downgrade():
    raise RuntimeError('具体考勤期间可能仍有锁定，请先核对保护范围，不能直接降级')
