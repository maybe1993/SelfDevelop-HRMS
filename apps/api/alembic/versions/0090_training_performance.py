"""按考核期保存培训权重及绩效负责人录入的其他成绩。"""
from alembic import op
import sqlalchemy as sa

revision = '0090_training_performance'
down_revision = '0089_employee_secondment'
branch_labels = None
depends_on = None

PERMISSIONS = (('performance:read', '查看绩效考核'), ('performance:score', '登记绩效分数'),
               ('performance:configure', '设置绩效考核期和权重'))


def times():
    return [sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
            for name in ('created_at', 'updated_at')]


def upgrade():
    op.create_table('performance_period',
        sa.Column('id', sa.Integer, primary_key=True), sa.Column('name', sa.String(100), nullable=False),
        sa.Column('start_date', sa.Date, nullable=False), sa.Column('end_date', sa.Date, nullable=False),
        *[sa.Column(name, sa.Numeric(5, 2), nullable=False) for name in ('training', 'completion', 'exams', 'hours')],
        sa.Column('actor_id', sa.Integer, sa.ForeignKey('app_user.id'), nullable=False), *times(),
        sa.UniqueConstraint('name', 'start_date', 'end_date'),
        sa.CheckConstraint('end_date >= start_date', name='period_dates'),
        sa.CheckConstraint('training BETWEEN 0 AND 100 AND completion BETWEEN 0 AND 100 AND '
                           'exams BETWEEN 0 AND 100 AND hours BETWEEN 0 AND 100 AND '
                           'completion + exams + hours = 100', name='valid_weights'))
    op.create_table('performance_other_score',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('period_id', sa.Integer, sa.ForeignKey('performance_period.id'), nullable=False),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id'), nullable=False),
        sa.Column('actor_id', sa.Integer, sa.ForeignKey('app_user.id'), nullable=False),
        sa.Column('score', sa.Numeric(5, 2), nullable=False), sa.Column('version', sa.Integer, nullable=False),
        *times(), sa.UniqueConstraint('period_id', 'employee_id', 'version'),
        sa.CheckConstraint('score BETWEEN 0 AND 100 AND version > 0', name='valid_score'))
    for code, name in PERMISSIONS:
        op.get_bind().execute(sa.text("INSERT INTO permission(code,name,module) VALUES (:code,:name,'performance') "
                                      "ON CONFLICT(code) DO NOTHING"), {'code': code, 'name': name})


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM performance_period)')):
        raise RuntimeError('已有绩效考核记录，请使用升级前备份恢复。')
    for code, _ in PERMISSIONS:
        op.get_bind().execute(sa.text('DELETE FROM permission WHERE code=:code'), {'code': code})
    op.drop_table('performance_other_score')
    op.drop_table('performance_period')
