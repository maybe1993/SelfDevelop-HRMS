"""已锁工资的个税历史只能新增，禁止删除单笔或清空整表。"""
from alembic import op


revision = '0115_preserve_tax_history'
down_revision = '0114_payroll_relock'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION reject_payroll_tax_removal() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '已锁定工资的个税记录必须保留，不能删除' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER preserve_payroll_tax_rows BEFORE DELETE ON payroll_tax_generation
        FOR EACH ROW EXECUTE FUNCTION reject_payroll_tax_removal()
    """)
    op.execute("""
        CREATE TRIGGER preserve_payroll_tax_table BEFORE TRUNCATE ON payroll_tax_generation
        FOR EACH STATEMENT EXECUTE FUNCTION reject_payroll_tax_removal()
    """)


def downgrade():
    op.execute('DROP TRIGGER preserve_payroll_tax_table ON payroll_tax_generation')
    op.execute('DROP TRIGGER preserve_payroll_tax_rows ON payroll_tax_generation')
    op.execute('DROP FUNCTION reject_payroll_tax_removal()')
