"""请假证明原件和查阅记录；旧单保持原样。"""
import sqlalchemy as sa
from alembic import op

revision = '0073_leave_proof_original'
down_revision = '0072_comp_expiry_policy'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('leave_proof',
        sa.Column('id', sa.Uuid, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('uploaded_by', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('filename', sa.String(180), nullable=False),
        sa.Column('media_type', sa.String(32), nullable=False),
        sa.Column('size_bytes', sa.Integer, nullable=False),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('content', sa.LargeBinary, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('instance_id', sa.BigInteger, sa.ForeignKey('flow_instance.id', ondelete='RESTRICT')),
        sa.Column('leave_record_id', sa.Integer, sa.ForeignKey('leave_record.id', ondelete='RESTRICT')),
        sa.Column('active', sa.Boolean, nullable=False, server_default=sa.true()),
        sa.CheckConstraint('size_bytes > 0 AND size_bytes <= 5242880 AND size_bytes = octet_length(content)', name='leave_proof_size'),
        sa.CheckConstraint('num_nonnulls(instance_id, leave_record_id) <= 1', name='leave_proof_one_target'),
        sa.CheckConstraint('active OR num_nonnulls(instance_id, leave_record_id) = 1', name='leave_proof_history_target'))
    for label, column in [('instance', 'instance_id'), ('record', 'leave_record_id')]:
        op.create_index('uq_leave_proof_current_' + label, 'leave_proof', [column], unique=True,
                        postgresql_where=sa.text(f'active AND {column} IS NOT NULL'))
    op.create_table('leave_proof_download',
        sa.Column('id', sa.BigInteger, primary_key=True),
        sa.Column('proof_id', sa.Uuid, sa.ForeignKey('leave_proof.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('user_id', sa.Integer, sa.ForeignKey('app_user.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('access_as', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index('ix_leave_proof_download_proof_id', 'leave_proof_download', ['proof_id'])


def downgrade():
    raise RuntimeError('请假证明和查看记录须保留。请使用已核对的备份恢复。')
