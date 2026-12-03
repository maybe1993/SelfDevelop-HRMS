"""明确启用排班变更审批，旧合规配置不自动启用。"""
from alembic import op
import sqlalchemy as sa
revision = '0084_schedule_change_approval'
down_revision = '0083_contract_attachments'
branch_labels = None
depends_on = None


def upgrade():
    def stamps():
        return [sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
                sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False)]
    op.create_table('schedule_change_version',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('source_id',sa.Integer(),sa.ForeignKey('schedule_compliance.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('version',sa.Integer(),nullable=False),sa.Column('start_date',sa.Date(),nullable=False),
        sa.Column('end_date',sa.Date(),nullable=False),sa.Column('employee_ids',sa.JSON(),nullable=False),
        sa.Column('snapshot',sa.JSON(),nullable=False),sa.Column('digest',sa.String(64),nullable=False),
        sa.Column('created_by',sa.Integer(),nullable=False),*stamps(),
        sa.UniqueConstraint('source_id','version',name='uq_schedule_change_source_version'))
    op.create_table('schedule_change_event',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('schedule_change_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('action',sa.String(16),nullable=False),sa.Column('actor_id',sa.Integer(),nullable=False),
        sa.Column('reason',sa.String(300),nullable=False),*stamps())


    op.create_table('schedule_change_request',
        sa.Column('instance_id',sa.BigInteger(),sa.ForeignKey('flow_instance.id',ondelete='RESTRICT'),primary_key=True),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('schedule_change_version.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('activation_id',sa.Integer(),sa.ForeignKey('schedule_change_event.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('employee_id',sa.Integer(),sa.ForeignKey('employee.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('work_date',sa.Date(),nullable=False),
        sa.Column('old_shift_id',sa.Integer(),sa.ForeignKey('attendance_shift.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('new_shift_id',sa.Integer(),sa.ForeignKey('attendance_shift.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('basis_digest',sa.String(64),nullable=False),
        sa.Column('applied',sa.Boolean(),nullable=False,server_default=sa.false()),*stamps())
    op.create_index('ix_schedule_change_request_employee_id','schedule_change_request',['employee_id'])


    op.get_bind().execute(sa.text(
        "INSERT INTO permission (code,name,module) VALUES (:code,:name,'attendance') ON CONFLICT (code) DO NOTHING"
    ), {'code':'attendance:schedule_approval_manage', 'name':'管理排班审批方案'})


def downgrade():
    connection = op.get_bind()
    for table in ('schedule_change_request', 'schedule_change_event', 'schedule_change_version'):
        if connection.scalar(sa.text(f'SELECT EXISTS (SELECT 1 FROM {table})')):
            raise RuntimeError('已有排班变更资料，请保留记录并先核对回退方案。')
    assigned = connection.scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM role_permission rp JOIN permission p ON p.id=rp.permission_id "
        "WHERE p.code='attendance:schedule_approval_manage')"))
    if assigned:
        raise RuntimeError('已有角色获准管理排班审批方案，请先核对授权并从升级前备份恢复。')
    connection.execute(sa.text("DELETE FROM permission WHERE code='attendance:schedule_approval_manage'"))
    op.drop_table('schedule_change_request')
    op.drop_table('schedule_change_event')
    op.drop_table('schedule_change_version')
