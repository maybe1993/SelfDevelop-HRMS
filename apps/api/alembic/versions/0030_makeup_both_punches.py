"""补卡规则可单独开启双侧补卡。"""
from alembic import op
import sqlalchemy as sa

revision = '0030_makeup_both_punches'
down_revision = '0029_makeup_revocation'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('makeup_rule', sa.Column('allow_both_punches', sa.Boolean(),
                                          nullable=False, server_default=sa.false()))


def downgrade():
    if op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM flow_instance WHERE business_type = 'makeup' "
        "AND (form_snapshot ->> 'out_date') IS NOT NULL)"
    )).scalar():
        raise RuntimeError('已有双侧补卡申请，请使用兼容双侧凭据的版本')
    op.drop_column('makeup_rule', 'allow_both_punches')
