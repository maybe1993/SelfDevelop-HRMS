"""公出出勤独立方案、启停历史与处理后结果；旧资料不自动补写。"""
from alembic import op
import sqlalchemy as sa

revision = '0048_public_attendance'
down_revision = '0047_payroll_tax_basis'
branch_labels = None
depends_on = None


def timestamps():
    return [sa.Column(k, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)
            for k in ('created_at', 'updated_at')]


def upgrade():
    bindings = []
    for kind in ('outing', 'trip'):
        for suffix, table in [('rule_id','public_outing_rule_version'), ('day_id','attendance_day_version'),
                              ('event_id','attendance_day_event')]:
            bindings.append(sa.Column(f'{kind}_{suffix}', sa.Integer(), sa.ForeignKey(table+'.id', ondelete='RESTRICT')))
    op.create_table('public_attendance_version',
        sa.Column('id',sa.Integer(),primary_key=True), sa.Column('name',sa.String(100),nullable=False),
        sa.Column('replaces_id',sa.Integer(),sa.ForeignKey('public_attendance_version.id',ondelete='RESTRICT')),
        *bindings, sa.Column('employee_ids',sa.JSON(),nullable=False),
        sa.Column('start_date',sa.Date(),nullable=False), sa.Column('end_date',sa.Date(),nullable=False),
        sa.Column('snapshot',sa.JSON(),nullable=False), sa.Column('digest',sa.String(64),nullable=False),
        sa.Column('created_by',sa.Integer(),nullable=False), *timestamps(),
        sa.CheckConstraint('end_date >= start_date',name='ck_public_attendance_dates'),
        sa.CheckConstraint('outing_rule_id IS NOT NULL OR trip_rule_id IS NOT NULL',name='ck_public_attendance_binding'),
        *[sa.CheckConstraint(f'({k}_rule_id IS NULL AND {k}_day_id IS NULL AND {k}_event_id IS NULL) OR '
                             f'({k}_rule_id IS NOT NULL AND {k}_day_id IS NOT NULL AND {k}_event_id IS NOT NULL)',
                             name=f'ck_public_attendance_{k}') for k in ('outing','trip')])
    op.create_table('public_attendance_event',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('public_attendance_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('action',sa.String(16),nullable=False),sa.Column('reason',sa.String(500),nullable=False),
        sa.Column('actor_id',sa.Integer(),nullable=False),*timestamps(),
        sa.CheckConstraint("action IN ('enabled','stopped')",name='ck_public_attendance_action'))
    for name in ('public_result','public_basis'):
        op.add_column('daily_attendance',sa.Column(name,sa.JSON(none_as_null=True),nullable=True))
    op.add_column('attendance_month_summary',sa.Column('public_summary',sa.JSON(none_as_null=True),nullable=True))


def downgrade():
    raise RuntimeError('公出出勤方案、启停历史和依据需要保留，请先核对兼容回退方案')
