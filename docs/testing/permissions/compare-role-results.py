"""按业务列出同版两次检查的操作记录和待补项，不汇总不同版本。"""
import json
from pathlib import Path
import re
import runpy
import sys

NAMES = {
    'attendance': '考勤', 'flow': '审批流程', 'insurance': '社保和公积金',
    'payroll': '工资', 'training': '培训', 'auth': '登录和账号', 'departments': '部门',
    'employees': '员工基础资料', 'hr': '人事管理', 'leave-proofs': '请假证明',
    'my': '员工中心', 'performance': '绩效', 'rbac': '角色管理',
    'staff-options': '人员选择', 'external': '外部系统',
}


def summarize(result):
    first, second = result['development'], result['production']
    if not first or first.keys() != second.keys() or len(first) != result['entries']:
        raise ValueError('两种设置的操作清单不同，请先核对原记录')
    groups = {}
    for key in sorted(first):
        scope = key.split('/')[3]
        group = groups.setdefault(scope, {'name': NAMES.get(scope, scope), 'operations': {}})
        both = set(first[key]).intersection(second[key])
        group['operations'][key] = {
            'development': first[key], 'production': second[key],
            'role_accepted_in_both': 'role accepted' in both,
            'role_forbidden_in_both': 'role forbidden' in both,
            'no_observation': not first[key] and not second[key],
            'different_results': set(first[key]) != set(second[key]),
        }

    def counts(rows):
        rows = list(rows)
        accepted = sum(row['role_accepted_in_both'] for row in rows)
        forbidden = sum(row['role_forbidden_in_both'] for row in rows)
        both = sum(row['role_accepted_in_both'] and row['role_forbidden_in_both'] for row in rows)
        return dict(total=len(rows), accepted=accepted, forbidden=forbidden, both=both,
                    accepted_only=accepted - both, forbidden_only=forbidden - both,
                    missing_success=len(rows) - accepted, missing_forbidden=len(rows) - forbidden,
                    unobserved=sum(row['no_observation'] for row in rows),
                    differing=sum(row['different_results'] for row in rows))

    for group in groups.values():
        group['summary'] = counts(group['operations'].values())
    total = counts(row for group in groups.values() for row in group['operations'].values())
    if total['total'] != result['entries'] or (not total['differing']) != result['both_modes_identical']:
        raise ValueError('逐项核对与原汇总不符')
    summary = {key: value for key, value in result.items() if key not in ('development', 'production')}
    return dict(summary, combined=total, groups=groups)


if __name__ == '__main__':
    if len(sys.argv) != 3 or not re.fullmatch('[a-f0-9]{64}', sys.argv[2]):
        raise SystemExit('请指定服务器检查目录名称，以及受测清单的完整指纹')
    try:
        read = runpy.run_path(str(Path(__file__).with_name('read-role-results.py')))['read']
        result = summarize(read(sys.argv[1], sys.argv[2]))
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
