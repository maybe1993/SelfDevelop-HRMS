"""培训报名按计划选择是否审批，待审批时预留名额。"""
from alembic import op
import sqlalchemy as sa

revision = '0060_training_reservations'
down_revision = '0059_payroll_source_documents'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('training_plan', sa.Column('approval_required', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table('training_reservation',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('instance_id', sa.BigInteger(), sa.ForeignKey('flow_instance.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('training_plan.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('enrollment_id', sa.Integer(), sa.ForeignKey('training_enrollment.id', ondelete='RESTRICT'), unique=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('held','released','confirmed')", name='training_reservation_status'),
        sa.CheckConstraint("(status = 'confirmed') = (enrollment_id IS NOT NULL)", name='training_reservation_enrollment'))
    for name, columns in [('person', ['plan_id','employee_id']), ('flow', ['instance_id'])]:
        op.create_index('uq_training_reservation_held_' + name, 'training_reservation', columns,
                        unique=True, postgresql_where=sa.text("status = 'held'"))
    op.create_index('ix_training_reservation_flow', 'training_reservation', ['instance_id'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS(SELECT 1 FROM training_reservation) OR EXISTS(SELECT 1 FROM training_plan WHERE approval_required)')):
        raise RuntimeError('已有审批报名设置或名额记录，请先备份，并按恢复方案处理。')
    op.drop_table('training_reservation')
    op.drop_column('training_plan', 'approval_required')
