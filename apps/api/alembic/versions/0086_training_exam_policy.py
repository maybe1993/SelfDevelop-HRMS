"""培训考试保留交卷时的及格标准、评分结果及给个人增加的补考机会。"""
from alembic import op
import sqlalchemy as sa

revision = '0086_training_exam_policy'
down_revision = '0085_punch_import_file'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('training_plan', sa.Column('passing_score', sa.Integer(), nullable=False, server_default='60'))
    op.add_column('training_plan', sa.Column('show_question_results', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('training_exam_attempt', sa.Column('passing_score', sa.Integer()))
    op.add_column('training_exam_attempt', sa.Column('question_results', sa.JSON()))
    op.create_table('training_exam_retry',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('attempt_id', sa.Integer(), sa.ForeignKey('training_exam_attempt.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('actor_id', sa.Integer(), nullable=False),
        sa.Column('reason', sa.String(300), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))


def downgrade():
    op.drop_table('training_exam_retry')
    op.drop_column('training_exam_attempt', 'question_results')
    op.drop_column('training_exam_attempt', 'passing_score')
    op.drop_column('training_plan', 'show_question_results')
    op.drop_column('training_plan', 'passing_score')
