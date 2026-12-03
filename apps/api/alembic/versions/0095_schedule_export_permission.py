"""单独授权导出员工排班。"""
from alembic import op
import sqlalchemy as sa

revision = '0095_schedule_export_permission'
down_revision = '0094_personnel_attachments'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("INSERT INTO permission (code,name,module) VALUES "
                       "('attendance:schedule_export','导出员工排班','attendance') ON CONFLICT (code) DO NOTHING"))


def downgrade():
    op.execute(sa.text("DELETE FROM permission WHERE code='attendance:schedule_export'"))
