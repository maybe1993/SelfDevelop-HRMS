"""保留补卡撤销原因、经办人和时间。"""
from alembic import op
import sqlalchemy as sa

revision = '0029_makeup_revocation'
down_revision = '0028_assignment_basis'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('punch_record', sa.Column('makeup_revocation', sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    if op.get_bind().execute(sa.text(
        'SELECT EXISTS (SELECT 1 FROM punch_record WHERE makeup_revocation IS NOT NULL)'
    )).scalar():
        raise RuntimeError('已有撤销补卡，降级会使旧卡重新参与考勤，请先制定数据回退方案')
    op.drop_column('punch_record', 'makeup_revocation')
