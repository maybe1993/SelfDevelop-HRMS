"""保存收款资料版本和工资代发记录。"""
from alembic import op
import sqlalchemy as sa

revision = '0097_payroll_bank_exports'
down_revision = '0096_flow_due_reminders'
branch_labels = None
depends_on = None

PERMISSIONS = (('payroll:bank_account_manage', '维护工资收款资料'), ('payroll:bank_export', '导出银行代发文件'))


def upgrade():
    op.execute('CREATE EXTENSION IF NOT EXISTS pgcrypto')
    op.create_table('payroll_bank_account',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('employee_id', sa.Integer, sa.ForeignKey('employee.id'), nullable=False),
        sa.Column('holder', sa.String(120), nullable=False),
        sa.Column('encrypted_number', sa.LargeBinary, nullable=False),
        sa.Column('last_four', sa.String(4), nullable=False),
        sa.Column('created_by', sa.Integer, sa.ForeignKey('app_user.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index('ix_payroll_bank_employee_version', 'payroll_bank_account', ['employee_id', 'id'])
    op.create_table('payroll_bank_export',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('task_id', sa.Integer, sa.ForeignKey('payroll_task.id'), nullable=False),
        sa.Column('created_by', sa.Integer, sa.ForeignKey('app_user.id'), nullable=False),
        sa.Column('operator_name', sa.String(128), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False))
    op.create_index('ix_payroll_bank_export_task', 'payroll_bank_export', ['task_id', 'id'])
    op.create_table('payroll_bank_export_line',
        sa.Column('export_id', sa.Integer, sa.ForeignKey('payroll_bank_export.id'), primary_key=True),
        sa.Column('detail_id', sa.Integer, sa.ForeignKey('payroll_detail.id'), primary_key=True),
        sa.Column('account_version_id', sa.Integer, sa.ForeignKey('payroll_bank_account.id'), nullable=False),
        sa.Column('employee_no', sa.String(32), nullable=False),
        sa.Column('net_pay', sa.Numeric(18,2), nullable=False))
    for code, name in PERMISSIONS:
        op.get_bind().execute(sa.text("INSERT INTO permission (code,name,module) VALUES (:code,:name,'payroll') "
                                      "ON CONFLICT (code) DO NOTHING"), dict(code=code, name=name))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM payroll_bank_account) '
                                    'OR EXISTS (SELECT 1 FROM payroll_bank_export)')):
        raise RuntimeError('已有收款资料或代发记录，请使用升级前的备份恢复。')
    for code, _ in PERMISSIONS:
        op.get_bind().execute(sa.text('DELETE FROM permission WHERE code=:code'), dict(code=code))
    op.drop_table('payroll_bank_export_line')
    op.drop_table('payroll_bank_export')
    op.drop_table('payroll_bank_account')
