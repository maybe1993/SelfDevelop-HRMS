"""保留各次个税过账的全年累计与逐月依据。"""

from alembic import op
import sqlalchemy as sa


revision = '0113_payroll_tax_generation'
down_revision = '0112_payroll_detail_revision'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'payroll_tax_generation',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('ledger_id', sa.Integer(), sa.ForeignKey('tax_ledger.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('ledger_version', sa.Integer(), nullable=False),
        sa.Column('cause_revision_id', sa.Integer(), sa.ForeignKey('payroll_reopen_revision.id', ondelete='RESTRICT')),
        sa.Column('cause_detail_id', sa.Integer(), sa.ForeignKey('payroll_detail.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('snapshot', sa.JSON(none_as_null=True), nullable=False),
        sa.Column('calculation_ref', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('ledger_id', 'ledger_version', name='uq_payroll_tax_generation_version'),
        sa.CheckConstraint('ledger_version >= 1', name=op.f('ck_payroll_tax_generation_positive_version')),
        sa.CheckConstraint("json_typeof(snapshot) = 'object'", name=op.f('ck_payroll_tax_generation_snapshot_object')),
        sa.CheckConstraint("calculation_ref ~ '^[0-9a-f]{64}$'", name=op.f('ck_payroll_tax_generation_calculation_ref_format')),
    )
    op.execute("""
        CREATE FUNCTION preserve_payroll_tax_generation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '锁定的个税过账依据只可追加，不能修改';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER preserve_payroll_tax_generation BEFORE UPDATE ON payroll_tax_generation
        FOR EACH ROW EXECUTE FUNCTION preserve_payroll_tax_generation()
    """)


def downgrade():
    op.execute('LOCK TABLE payroll_tax_generation IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM payroll_tax_generation)')):
        raise RuntimeError('已有个税过账依据，请先保留全年的各次记录，不能直接降级。')
    op.execute('DROP TRIGGER preserve_payroll_tax_generation ON payroll_tax_generation')
    op.execute('DROP FUNCTION preserve_payroll_tax_generation()')
    op.drop_table('payroll_tax_generation')
