"""跨天归属具名方案及版本；不自动创建或启用正式方案。"""
from alembic import op
import sqlalchemy as sa
revision='0027_day_ownership'
down_revision='0026_overtime_source'
branch_labels=None
depends_on=None

def upgrade():
 for name,columns in [
 ('attendance_day_plan',[sa.Column('id',sa.Integer(),primary_key=True),sa.Column('scenario',sa.String(32),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False)]),
 ('attendance_day_version',[sa.Column('id',sa.Integer(),primary_key=True),sa.Column('plan_id',sa.Integer(),sa.ForeignKey('attendance_day_plan.id',ondelete='RESTRICT'),nullable=False),sa.Column('version',sa.Integer(),nullable=False),sa.Column('effective_from',sa.Date(),nullable=False),sa.Column('effective_to',sa.Date(),nullable=False),sa.Column('snapshot',sa.JSON(),nullable=False),sa.Column('digest',sa.String(64),nullable=False),sa.Column('created_by',sa.Integer(),nullable=False),sa.UniqueConstraint('plan_id','version',name='uq_day_plan_version')]),
 ('attendance_day_event',[sa.Column('id',sa.Integer(),primary_key=True),sa.Column('version_id',sa.Integer(),sa.ForeignKey('attendance_day_version.id',ondelete='RESTRICT'),nullable=False),sa.Column('action',sa.String(16),nullable=False),sa.Column('actor_id',sa.Integer(),nullable=False)])]:
  op.create_table(name,*columns,sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),sa.Column('updated_at',sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False))
def downgrade():
 for name in ('attendance_day_event','attendance_day_version','attendance_day_plan'):op.drop_table(name)
