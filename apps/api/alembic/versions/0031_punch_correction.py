"""保留设备来源及更正关系，旧记录保留原值。"""
from alembic import op
import sqlalchemy as sa

revision = '0031_punch_correction'
down_revision = '0030_makeup_both_punches'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('attendance_import_batch', sa.Column('authenticated_device', sa.Boolean(),
                                                       nullable=False, server_default=sa.false()))
    op.add_column('makeup_rule', sa.Column('allow_punch_correction', sa.Boolean(),
                                          nullable=False, server_default=sa.false()))
    op.add_column('punch_record', sa.Column('replacement_punch_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_punch_record_replacement', 'punch_record', 'punch_record',
                          ['replacement_punch_id'], ['id'])


def downgrade():
    if op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM flow_instance WHERE business_type = 'makeup' "
        "AND form_snapshot ->> 'correct_existing' = 'true') OR "
        "EXISTS (SELECT 1 FROM punch_record WHERE replacement_punch_id IS NOT NULL)"
    )).scalar():
        raise RuntimeError('已有打卡更正记录，请使用兼容更正凭据的版本')
    op.drop_constraint('fk_punch_record_replacement', 'punch_record', type_='foreignkey')
    op.drop_column('punch_record', 'replacement_punch_id')
    op.drop_column('makeup_rule', 'allow_punch_correction')
    op.drop_column('attendance_import_batch', 'authenticated_device')
