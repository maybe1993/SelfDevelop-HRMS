"""允许系统管理员设置登录密码要求。"""
from alembic import op
import sqlalchemy as sa

revision = '0099_password_policy'
down_revision = '0098_payroll_lock_operator'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('password_policy',
        sa.Column('id', sa.Integer, primary_key=True, autoincrement=False),
        sa.Column('enabled', sa.Boolean, nullable=False),
        sa.Column('min_length', sa.Integer, nullable=False),
        sa.Column('min_types', sa.Integer, nullable=False),
        sa.Column('version', sa.Integer, nullable=False),
        sa.CheckConstraint('id = 1 AND min_length BETWEEN 8 AND 64 AND min_types BETWEEN 1 AND 4 AND version > 0',
                           name='valid_policy'))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM password_policy)')):
        raise RuntimeError('已保存密码规则，请使用升级前的备份恢复。')
    op.drop_table('password_policy')
