"""在部门档案保存 HR 指定的负责人。"""
from alembic import op
import sqlalchemy as sa

revision = '0077_department_leader'
down_revision = '0076_canvas_progress'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('department', sa.Column('leader_employee_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_department_leader_employee', 'department', 'employee',
                          ['leader_employee_id'], ['id'], ondelete='SET NULL')


def downgrade():
    op.drop_constraint('fk_department_leader_employee', 'department', type_='foreignkey')
    op.drop_column('department', 'leader_employee_id')
