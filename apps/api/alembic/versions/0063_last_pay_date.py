"""分别保留离职员工的最后工作日期和最后计薪日期。"""
from alembic import op
import sqlalchemy as sa

revision = '0063_last_pay_date'
down_revision = '0062_personnel_approval_effects'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('employee', sa.Column('last_pay_date', sa.Date(), nullable=True))
    op.add_column('lifecycle_event', sa.Column('last_pay_date', sa.Date(), nullable=True))
    # 0062 的命名约定会给显式名称再加表名前缀，按实际定义定位原约束。
    op.execute("""
        DO $$
        DECLARE installed_name text;
        BEGIN
            SELECT conname INTO STRICT installed_name FROM pg_constraint
            WHERE conrelid = 'personnel_approval_effect'::regclass
              AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%business_type%';
            EXECUTE format('ALTER TABLE personnel_approval_effect DROP CONSTRAINT %I', installed_name);
        END $$;
    """)
    op.create_check_constraint(op.f('ck_personnel_approval_effect_personnel_effect_kind'),
        'personnel_approval_effect', "business_type IN ('regular','transfer','resign')")


def downgrade():
    raise RuntimeError('已登记的离职计薪日期须保留，请从核对过的备份恢复。')
