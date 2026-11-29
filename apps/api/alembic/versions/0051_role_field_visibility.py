"""明确保存旧角色原有显示入口；新角色默认隐藏，不改业务资料。"""
import json
from alembic import op
import sqlalchemy as sa

revision = '0051_role_field_visibility'
down_revision = '0050_piecework_sources'
branch_labels = None
depends_on = None


def _legacy(codes, is_super):
    # 迁移规则固定在本文件，不能随未来应用代码的变化漂移。
    result = {}
    def allow(code, context, mode='visible'):
        result.setdefault(code, {})[context] = mode
    if is_super or codes & {'employee:read', 'employee:write'}:
        allow('employee:view_contact', 'personnel')
        allow('employee:view_identity', 'personnel', 'masked')
        allow('employee:view_dates', 'personnel')
        allow('employee:view_dates', 'organization')
        allow('employee:view_other_sensitive', 'personnel')
    if is_super or codes & {'payroll:read', 'payroll:write', 'payroll:calculate', 'payroll:lock',
                            'payroll:adjust', 'payroll:issue_payslip', 'salary:write'}:
        allow('payroll:view_amount', 'payroll')
        allow('employee:view_dates', 'payroll')
    if is_super or codes & {'payroll:piecework_read', 'payroll:piecework_write', 'payroll:piecework_review'}:
        allow('payroll:view_amount', 'piecework')
    if is_super or codes & {'insurance:read', 'insurance:write'}:
        allow('insurance:view_base', 'insurance')
    if is_super or codes & {'flow:read', 'flow:write', 'portal:access'}:
        for code in ['payroll:view_amount', 'insurance:view_base', 'employee:view_contact',
                     'employee:view_identity', 'employee:view_dates', 'employee:view_bank',
                     'flow:view_other_sensitive']:
            allow(code, 'approval')
    return result


def upgrade():
    op.add_column('role', sa.Column('field_visibility', sa.JSON(none_as_null=True),
                                   nullable=False, server_default=sa.text("'{}'")))
    db = op.get_bind()
    rows = db.execute(sa.text('''
        SELECT r.id, r.is_super, array_remove(array_agg(p.code),NULL) AS codes
        FROM role r LEFT JOIN role_permission rp ON rp.role_id=r.id
        LEFT JOIN permission p ON p.id=rp.permission_id
        GROUP BY r.id, r.is_super ORDER BY r.id
    ''')).mappings().all()
    for row in rows:
        policy = _legacy(set(row['codes']), row['is_super'])
        db.execute(sa.text('UPDATE role SET field_visibility=CAST(:policy AS JSON) WHERE id=:id'),
                   {'id': row['id'], 'policy': json.dumps(policy, sort_keys=True)})
    # 旧登录里没有新的明确设置；只撤销实际具有这些入口的角色成员登录。
    db.execute(sa.text('''
        UPDATE app_user SET session_version=session_version+1
        WHERE id IN (
            SELECT ur.user_id FROM user_role ur JOIN role r ON r.id=ur.role_id
            WHERE r.status='active' AND r.field_visibility::jsonb <> '{}'::jsonb
        )
    '''))


def downgrade():
    raise RuntimeError('角色显示设置和登录保护需要保留，请先核对兼容回退方案')
