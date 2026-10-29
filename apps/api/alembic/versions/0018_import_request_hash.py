"""导入批次内容指纹；历史批次保留NULL，不猜算原请求。"""
from alembic import op
import sqlalchemy as sa
revision='0018_import_request_hash'
down_revision='0017_session_version'
branch_labels=None
depends_on=None

def upgrade():op.add_column('attendance_import_batch',sa.Column('request_hash',sa.String(64),nullable=True))
def downgrade():op.drop_column('attendance_import_batch','request_hash')
