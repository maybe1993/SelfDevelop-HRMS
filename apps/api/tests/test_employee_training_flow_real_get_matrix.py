"""18个页面的正常角色读取：真实绑定、有内容的本人资料；仅准备。"""
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.core.session import invalidate_sessions_for_users
from app.models.approval import (FlowActionLog, FlowCC, FlowInstance, FlowNodeDef,
    FlowNodeInstance, FlowTemplate, FlowTemplateVersion, PublicOutingApprovalEffect)
from app.models.attendance import (AttendanceChange, AttendanceShift, AttendanceSpecial,
    DailyAttendance, MakeupRule, PunchRecord, ShiftSchedule)
from app.models.hr import Contract
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.system import (DataScopeRule, Employee, Permission, Position, Role,
    RolePermission, User, UserRole)
from app.models.training import (ExamPaper, ExamQuestion, PlanExamPaper, TrainingCourse,
    TrainingEnrollment, TrainingExamAttempt, TrainingPlan, TrainingPlanCourse)
from app.services.makeup_completion import SHANGHAI
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401


ROOT = '/api/v1'
PORTAL = ['summary', 'makeup_hints', 'requests', 'requests_page', 'contracts',
          'my_training', 'catalog', 'my_exam', 'public_source']
TRAINING = ['courses', 'questions', 'paper', 'papers', 'plan_paper']
FLOW = ['business_types', 'templates', 'template', 'designer_options']
READ_MODELS = (Employee, Position, Contract, TrainingCourse, TrainingPlan, TrainingPlanCourse,
    TrainingEnrollment, ExamQuestion, ExamPaper, PlanExamPaper, TrainingExamAttempt,
    FlowTemplate, FlowTemplateVersion, FlowNodeDef, FlowInstance, FlowNodeInstance,
    FlowActionLog, FlowCC, PublicOutingApprovalEffect, AttendanceSpecial, AttendanceShift,
    ShiftSchedule, PunchRecord, DailyAttendance, AttendanceChange, MakeupRule,
    PayrollTask, PayrollDetail, PayrollDetailItem, TaxLedger)
ANSWER_KEYS = {'answer', 'answers', 'correct_answer', 'correct_answers', 'answer_key', 'explanation'}


def require(value, message):
    if not value:
        raise AssertionError(message)


def good(response, status=200):
    assert response.status_code == status
    return response.json()


async def state(s):
    async with s.factory() as db:
        return {model.__tablename__: {
            tuple(row[c.name] for c in model.__table__.primary_key.columns): deepcopy(dict(row))
            for row in (await db.execute(select(model.__table__))).mappings()}
            for model in READ_MODELS}


async def unchanged(s, before):
    require(await state(s) == before, '读取或切换测试角色改变了原业务资料，不能通过')


def no_answers(value):
    if isinstance(value, dict):
        require(not ANSWER_KEYS.intersection(value), '员工考试或试卷下发包含答案或解答字段')
        for item in value.values():
            no_answers(item)
    elif isinstance(value, list):
        for item in value:
            no_answers(item)


def no_account_secrets(value):
    if isinstance(value, dict):
        require(not {'password', 'password_hash', 'reset_password', 'failed_attempts',
                     'locked_until', 'session_version'}.intersection(value), '目录泄露账号私密字段')
        for item in value.values():
            no_account_secrets(item)
    elif isinstance(value, list):
        for item in value:
            no_account_secrets(item)


async def reader(s, permissions, scope='company', visibility=None):
    roles = good(await s.admin.get(ROOT + '/rbac/roles'))
    previous = next(row['field_visibility'] for row in roles if row['id'] == s.rid)
    good(await patch_role(s.admin, s.rid, dict(permission_codes=permissions,
        data_scope_type=scope, field_visibility=visibility or {}, expected_field_visibility=previous)))
    client, response = await s.login()
    good(response)
    me = good(await client.get(ROOT + '/auth/me'))
    require(me['user_id'] == s.uid and me['employee_id'] == s.people[0]
            and not me['is_super'] and set(me['permissions']) == set(permissions),
            '角色对照没有使用实际绑定本人的普通账号')
    require(bool(client.cookies.get('session_id')), '必须正常登录取得真实Cookie')
    return client


@pytest_asyncio.fixture
async def training_read_sources(training_writer):
    s = training_writer
    s.rm_prefix = 'RM-' + uuid4().hex[:12]
    s.rm_plans, s.rm_other_uid, s.rm_other_role = [], None, None
    s.rm_paper = s.rm_question = None
    try:
        async with s.factory() as db:
            portal = await db.scalar(select(Permission.id).where(Permission.code == 'portal:access'))
            require(portal is not None, '原真实角色准备没有员工中心许可')
            role = Role(code=s.rm_prefix, name='读取矩阵另一个普通员工',
                        data_scope_type='company', status='active', field_visibility={})
            db.add(role); await db.flush(); s.rm_other_role = role.id
            other = User(username=s.rm_prefix, display_name='有内容的另一员工账号',
                password_hash=hash_password(s.password), employee_id=s.people[2],
                status='active', must_change_password=False)
            db.add(other); await db.flush(); s.rm_other_uid = other.id
            db.add_all([UserRole(user_id=other.id, role_id=role.id),
                        RolePermission(role_id=role.id, permission_id=portal)])
            await db.commit()
        s.rm_other = s.client()
        good(await s.rm_other.post(ROOT + '/auth/login', json={'username': s.rm_prefix, 'password': s.password}))
        s.rm_other.headers['X-CSRF-Token'] = s.rm_other.cookies.get('csrf_token')
        other_me = good(await s.rm_other.get(ROOT + '/auth/me'))
        require(other_me['user_id'] == s.rm_other_uid and other_me['employee_id'] == s.people[2]
                and not other_me['is_super'] and set(other_me['permissions']) == {'portal:access'},
                '他人对照必须是有真实员工关联的普通账号')
        require(bool(s.rm_other.cookies.get('session_id')), '另一员工必须持有正常登录Cookie')
        good(await s.admin.put(f'{ROOT}/training/courses/{s.course}', json=dict(
            description=s.rm_prefix + '课程内容', lecturer='合成讲师', content_outline='有内容的课程大纲')))
        for suffix in ('主计划', '仅另一人报名'):
            plan = good(await s.admin.post(ROOT + '/training/plans', json=dict(course_id=s.course,
                title=s.rm_prefix + suffix, training_date=(date.today() + timedelta(days=30)).isoformat(),
                location='有内容的合成教室', capacity=20, max_exam_attempts=2)), 201)
            s.rm_plans.append(plan['plan_id'])
            good(await s.admin.post(f'{ROOT}/training/plans/{plan["plan_id"]}/publish', json={}))
        question = good(await s.admin.post(ROOT + '/training/questions', json=dict(course_id=s.course,
            question_type='true_false', stem=s.rm_prefix + '有内容的判断题', answer='true', difficulty=1)), 201)
        s.rm_question = question['question_id']
        paper = good(await s.admin.post(ROOT + '/training/papers/manual', json=dict(course_id=s.course,
            title=s.rm_prefix + '固定试卷', question_ids=[s.rm_question])), 201)
        s.rm_paper = paper['paper_id']
        good(await s.admin.put(f'{ROOT}/training/plans/{s.rm_plans[0]}/paper', json={'paper_id': s.rm_paper}))
        for client, answer, expected in [(s.worker, 'true', 100), (s.rm_other, 'false', 0)]:
            good(await client.post(f'{ROOT}/my/training/catalog/{s.rm_plans[0]}/self-enroll', json={}), 201)
            result = good(await client.post(f'{ROOT}/my/training/catalog/{s.rm_plans[0]}/exam/submit',
                json={'answers': {str(s.rm_question): answer}, 'duration_seconds': 10}))
            require(result['score'] == expected, '考试正常交卷没有形成两份不同的本人结果')
        good(await s.rm_other.post(f'{ROOT}/my/training/catalog/{s.rm_plans[1]}/self-enroll', json={}), 201)
        async with s.factory() as db:
            s.rm_entries = {who: set((await db.scalars(select(TrainingEnrollment.id).where(
                TrainingEnrollment.employee_id == eid))).all())
                for who, eid in [('own', s.people[0]), ('other', s.people[2])]}
        yield s
    finally:
        async with s.factory() as db:
            for model in (TrainingExamAttempt, TrainingEnrollment, PlanExamPaper, TrainingPlanCourse):
                await db.execute(delete(model).where(model.plan_id.in_(s.rm_plans)))
            await db.execute(delete(TrainingPlan).where(TrainingPlan.id.in_(s.rm_plans)))
            if s.rm_paper is not None:
                await db.execute(delete(ExamPaper).where(ExamPaper.id == s.rm_paper))
            if s.rm_question is not None:
                await db.execute(delete(ExamQuestion).where(ExamQuestion.id == s.rm_question))
            if s.rm_other_uid is not None:
                await db.execute(delete(UserRole).where(UserRole.user_id == s.rm_other_uid))
                await db.execute(delete(User).where(User.id == s.rm_other_uid))
            if s.rm_other_role is not None:
                for model in (RolePermission, DataScopeRule):
                    await db.execute(delete(model).where(model.role_id == s.rm_other_role))
                await db.execute(delete(Role).where(Role.id == s.rm_other_role))
            await db.commit()
        if s.rm_other_uid is not None:
            await invalidate_sessions_for_users(s.redis, [s.rm_other_uid])


def definition(uid):
    return {'nodes': [
        {'id': 'review', 'name': '另一人核对', 'type': 'approval',
         'approver_rule': {'type': 'specified_user', 'user_ids': [uid]}},
        {'id': 'end', 'name': '结束', 'type': 'end'}], 'config': {'auto_pass_same_person': False}}


async def new_template(s):
    require(not any(row['business_type'] == 'outing' for row in good(await s.admin.get(ROOT + '/flow/templates'))),
            '隔离库已有外出模板，不得覆盖原资料')
    created = good(await s.admin.post(ROOT + '/flow/templates', json=dict(business_type='outing',
        name=s.rm_prefix + '外出流程', definition=definition(s.aid))), 201)
    s.rm_template, s.rm_version = created['id'], created['version_id']
    good(await s.admin.post(f'{ROOT}/flow/templates/{created["id"]}/publish', json={}))
    return created['id'], created['version_id']


async def remove_template(db, template_id, version_id):
    if template_id is not None:
        template = await db.get(FlowTemplate, template_id)
        template.current_version_id = None
        await db.flush()
        await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id == version_id))
        await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == template_id))
        await db.delete(template)


@pytest_asyncio.fixture
async def portal_read_sources(training_read_sources):
    s = training_read_sources
    s.rm_template = s.rm_version = s.rm_rule = s.rm_shift = None
    s.rm_instances, s.rm_contracts = {}, {}
    day = datetime.now(SHANGHAI).date() - timedelta(days=1)
    s.rm_day = day
    try:
        # 审批人绑定第三位真实员工，与两位申请人不同；绑定后正常重新登录。
        good(await patch_user(s.admin, s.aid, {'employee_id': s.people[1]}))
        s.admin, response = await s.login(is_admin=True)
        good(response)
        me = good(await s.admin.get(ROOT + '/auth/me'))
        require(me['employee_id'] == s.people[1], '审批人没有实际员工关联')
        await new_template(s)
        for who, client, uid in [('own', s.worker, s.uid), ('other', s.rm_other, s.rm_other_uid)]:
            created = good(await client.post(ROOT + '/my/requests', json=dict(request_type='outing',
                title=s.rm_prefix + who, request_id=str(uuid4()), detail=dict(date=day.isoformat(),
                    start_time='09:00', end_time='10:00', destination=s.rm_prefix + who))), 201)
            iid = created['instance_id']; s.rm_instances[who] = iid
            async with s.factory() as db:
                node = await db.scalar(select(FlowNodeInstance.id).where(
                    FlowNodeInstance.instance_id == iid, FlowNodeInstance.assignee_id == s.aid,
                    FlowNodeInstance.status == 'pending'))
                instance = await db.get(FlowInstance, iid)
                require(node is not None and instance.applicant_id == uid and uid != s.aid,
                        '可信来源必须由不同的实际申请人与审批人形成')
            good(await s.admin.post(f'{ROOT}/my/todo/{node}/act', json={'action': 'approve'}))
            source = good(await client.get(f'{ROOT}/my/requests/{iid}/public-outing-source'))
            require(source['verified'] and source['status'] == 'approved'
                    and source['detail']['destination'] == s.rm_prefix + who, '正常批准未形成可信公出来源')
        for who, eid in [('own', s.people[0]), ('other', s.people[2])]:
            number = s.rm_prefix + who
            contract = good(await s.admin.post(ROOT + '/hr/contracts', params={'employee_id': eid},
                json=dict(contract_no=number, contract_type='fixed_term', contract_category='labor',
                    start_date='2025-01-01', end_date='2030-12-31', signed_date='2025-01-01', probation_months=1)), 201)
            s.rm_contracts[who] = contract['id']
        rule = good(await s.admin.post(ROOT + '/attendance/settings/makeup-rules', json=dict(
            name=s.rm_prefix + '提示规则', allow_makeup=True, scope_type='employee',
            scope_values=[s.people[0], s.people[2]], hint_mode='recent_days', hint_recent_days=7)), 201)
        s.rm_rule = rule['id']
        async with s.factory() as db:
            shift = AttendanceShift(code=s.rm_prefix, name='读取矩阵工作班', start_minute=540,
                end_minute=1080, break_start_minute=720, break_end_minute=780, status='active')
            db.add(shift); await db.flush(); s.rm_shift = shift.id
            for who, eid, minute in [('own', s.people[0], 557), ('other', s.people[2], 639)]:
                db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=shift.id))
                db.add_all([PunchRecord(employee_id=eid, work_date=day, punch_type=side,
                    punch_minute=clock, source_system='csv', external_id=s.rm_prefix + who + side,
                    content_hash='e' * 64) for side, clock in [('punch_in', minute), ('punch_out', 1080)]])
            await db.commit()
        good(await s.admin.post(ROOT + '/attendance/calculate', json=dict(
            employee_ids=[s.people[0], s.people[2]], start_date=day.isoformat(), end_date=day.isoformat(), use_schedule=True)))
        async with s.factory() as db:
            s.rm_attendance = {}
            for who, eid in [('own', s.people[0]), ('other', s.people[2])]:
                row = await db.scalar(select(DailyAttendance).where(
                    DailyAttendance.employee_id == eid, DailyAttendance.work_date == day))
                require(row is not None and row.actual_minutes > 0 and row.late_minutes > 0,
                        '个人考勤与补卡提示必须有正常计算且非空的实际资料')
                s.rm_attendance[who] = {'actual': row.actual_minutes, 'late': row.late_minutes}
            require(s.rm_attendance['own'] != s.rm_attendance['other'], '两位员工需要不同的实际考勤内容')
        yield s
    finally:
        async with s.factory() as db:
            ids = list(s.rm_instances.values())
            await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id.in_([s.people[0], s.people[2]])))
            await db.execute(delete(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.instance_id.in_(ids)))
            await db.execute(delete(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id.in_(ids)))
            for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(ids)))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(ids)))
            await remove_template(db, s.rm_template, s.rm_version)
            for model in (Contract, DailyAttendance, PunchRecord, ShiftSchedule):
                await db.execute(delete(model).where(model.employee_id.in_([s.people[0], s.people[2]])))
            if s.rm_rule is not None:
                await db.execute(delete(MakeupRule).where(MakeupRule.id == s.rm_rule))
            if s.rm_shift is not None:
                await db.execute(delete(AttendanceShift).where(AttendanceShift.id == s.rm_shift))
            admin = await db.get(User, s.aid); admin.employee_id = None
            await db.commit()


@pytest_asyncio.fixture
async def flow_read_sources(training_writer):
    s = training_writer
    s.rm_prefix = 'RF-' + uuid4().hex[:12]
    s.rm_template = s.rm_version = s.rm_position = None
    try:
        await new_template(s)
        position = good(await s.admin.post(ROOT + '/hr/positions', json=dict(code=s.rm_prefix,
            name='有内容的审批岗位选项', department_id=s.departments[0], level=1)), 201)
        s.rm_position = position['id']
        yield s
    finally:
        async with s.factory() as db:
            await remove_template(db, s.rm_template, s.rm_version)
            if s.rm_position is not None:
                await db.execute(delete(Position).where(Position.id == s.rm_position))
            await db.commit()


def portal_route(s, key, who='own'):
    paths = {
        'summary': '/my/attendance/summary', 'makeup_hints': '/my/makeup-hints',
        'requests': '/my/requests', 'requests_page': '/my/requests/page',
        'contracts': '/my/contracts', 'my_training': '/my/training',
        'catalog': '/my/training/catalog', 'my_exam': f'/my/training/catalog/{s.rm_plans[0]}/exam',
        'public_source': f'/my/requests/{s.rm_instances[who]}/public-outing-source',
    }
    return ROOT + paths[key], ({'period': s.rm_day.strftime('%Y-%m')} if key == 'summary' else {})


def portal_value(s, key, body, who):
    if key == 'summary':
        expected = s.rm_attendance[who]
        require(len(body['days']) == 1 and body['days'][0]['work_date'] == s.rm_day.isoformat(), '本人考勤日期不符')
        require(body['days'][0]['actual_minutes'] == expected['actual']
                and body['summary']['late_minutes'] == expected['late'], '考勤内容不是实际绑定员工的数据')
    elif key == 'makeup_hints':
        require(body['visible'] and not body['pending'] and len(body['days']) == 1, '补卡提示缺少新鲜且有内容的本人资料')
        require(body['days'][0]['work_date'] == s.rm_day.isoformat()
                and body['days'][0]['late_minutes'] == s.rm_attendance[who]['late'], '补卡提示出现他人资料')
    elif key in ('requests', 'requests_page'):
        rows = body if key == 'requests' else body['items']
        if key == 'requests_page':
            require(body['total'] == 1 and body['page'] == 1, '本人申请分页数量不符')
        require(len(rows) == 1 and rows[0]['instance_id'] == s.rm_instances[who]
                and rows[0]['title'] == s.rm_prefix + who and rows[0]['status'] == 'approved',
                '申请列表不属于当前真实申请人')
    elif key == 'contracts':
        require(len(body) == 1 and body[0]['contract_no'] == s.rm_prefix + who
                and body[0]['start_date'] == '2025-01-01' and body[0]['end_date'] == '2030-12-31',
                '个人合同不是绑定员工的有内容合同')
    elif key == 'my_training':
        require({row['enrollment_id'] for row in body} == s.rm_entries[who], '个人培训包含他人报名或漏掉本人记录')
        own = next(row for row in body if row['plan_title'] == s.rm_prefix + '主计划')
        require(own['score'] == (100 if who == 'own' else 0)
                and own['location'] == '有内容的合成教室', '个人培训成绩不是绑定员工的记录')
    elif key == 'catalog':
        rows = {row['plan_id']: row for row in body}
        require(set(s.rm_plans) <= set(rows), '共用报名目录缺少实际发布的计划')
        require(rows[s.rm_plans[0]]['enrolled_by_me'] is True
                and rows[s.rm_plans[1]]['enrolled_by_me'] is (who == 'other'), '目录中的本人报名标记串人')
        for pid in s.rm_plans:
            require(rows[pid]['description'] == s.rm_prefix + '课程内容', '开放目录没有实际课程内容')
            require(not {'employee_id', 'participants', 'enrollments', 'score', 'answers'} & set(rows[pid]),
                    '共用培训目录返回了其他人员的明细')
    elif key == 'my_exam':
        require(body['plan_id'] == s.rm_plans[0] and body['paper_id'] == s.rm_paper
                and body['question_count'] == 1, '员工考试没有实际题目')
        require(body['last_attempt']['score'] == (100 if who == 'own' else 0)
                and body['attempts_used'] == 1 and body['attempts_left'] == 1, '考试回读泄露他人作答结果')
        require(body['questions'][0]['id'] == s.rm_question
                and set(body['questions'][0]) == {'id', 'question_type', 'stem', 'options'}, '员工试题下发字段不符')
        no_answers(body)
    elif key == 'public_source':
        require(body['verified'] is True and body['can_cancel'] is False and body['status'] == 'approved'
                and body['instance_id'] == s.rm_instances[who]
                and body['detail']['destination'] == s.rm_prefix + who, '个人公出来源未核对到本人真实批准内容')


@pytest.mark.asyncio
@pytest.mark.parametrize('key', PORTAL)
async def test_portal_gets_use_real_bound_person_and_role(portal_read_sources, key):
    s = portal_read_sources
    path, params = portal_route(s, key)
    before = await state(s)
    own = await reader(s, ['portal:access'])
    portal_value(s, key, good(await own.get(path, params=params)), 'own')
    await unchanged(s, before)
    results = {'normal': 200}
    # 两种正常数据范围下，个人页面均展示当前绑定本人的实际资料。
    for scope in ('company', 'self'):
        current = await reader(s, ['portal:access'], scope)
        portal_value(s, key, good(await current.get(path, params=params)), 'own')
        await unchanged(s, before)
        results[scope + '_own_page'] = 200
    # 另一位员工使用自己的账号和自己的入口，内容应对应他的实际记录。
    other_path, other_params = portal_route(s, key, 'other')
    portal_value(s, key, good(await s.rm_other.get(other_path, params=other_params)), 'other')
    results['second_employee_own_page'] = 200
    if key == 'my_exam':
        combined = await reader(s, ['portal:access', 'training:read'])
        portal_value(s, key, good(await combined.get(path, params=params)), 'own')
        results['training_manager_exam_still_no_answers'] = 200
    await unchanged(s, before)
    print('PORTAL_REAL_GET_MATRIX ' + json.dumps(dict(endpoint=key, statuses=results,
        real_cookie=True, actual_employee_binding=True, nonempty_resources=True,
        business_rows_unchanged=True, approved_sources_created_by_normal_other_approval=True)))


def training_route(s, key):
    return ROOT + {'courses': '/training/courses', 'questions': '/training/questions',
        'paper': f'/training/papers/{s.rm_paper}', 'papers': '/training/papers',
        'plan_paper': f'/training/plans/{s.rm_plans[0]}/exam-paper'}[key]


def training_value(s, key, body):
    if key == 'courses':
        row = next(row for row in body if row['id'] == s.course)
        require(row['description'] == s.rm_prefix + '课程内容'
                and row['content_outline'] == '有内容的课程大纲', '课程正向资源为空或缺失')
    elif key == 'questions':
        row = next(row for row in body if row['id'] == s.rm_question)
        require(row['answer'] == 'true' and row['stem'] == s.rm_prefix + '有内容的判断题',
                '有明确培训读取许可的题库管理人员不能核对实际题目和答案')
    elif key == 'paper':
        require(body['paper_id'] == s.rm_paper and body['question_count'] == 1
                and body['questions'][0]['id'] == s.rm_question, '试卷正向缺少实际题目')
        no_answers(body)
    elif key == 'papers':
        row = next(row for row in body if row['id'] == s.rm_paper)
        require(row['question_count'] == 1 and row['source'] == 'manual', '试卷目录没有正常创建的试卷')
        no_answers(body)
    elif key == 'plan_paper':
        require(body['paper_id'] == s.rm_paper and body['question_count'] == 1,
                '计划关联试卷正向不是实际挂接的资源')
        no_answers(body)


@pytest.mark.asyncio
@pytest.mark.parametrize('key', TRAINING)
async def test_training_catalogs_require_real_function_and_separate_answers(training_read_sources, key):
    s = training_read_sources
    path = training_route(s, key)
    before = await state(s)
    results = {}
    for mode, permissions, scope, expected in [
        ('company_reader', ['training:read'], 'company', 200),
        ('self_reader_shared_catalog', ['training:read'], 'self', 200),
        ('training_manager_reader', ['training:read', 'training:write'], 'company', 200),
    ]:
        current = await reader(s, permissions, scope)
        response = await current.get(path, params={'course_id': s.course})
        assert response.status_code == expected
        results[mode] = response.status_code
        training_value(s, key, response.json())
        await unchanged(s, before)
    await unchanged(s, before)
    print('TRAINING_REAL_GET_MATRIX ' + json.dumps(dict(endpoint=key, statuses=results,
        nonempty_resources=True, shared_catalog_uses_function_permission=True,
        management_question_answers_intentional=key == 'questions', business_rows_unchanged=True)))


def flow_route(s, key):
    return ROOT + {'business_types': '/flow/business-types', 'templates': '/flow/templates',
        'template': f'/flow/templates/{s.rm_template}', 'designer_options': '/flow/designer-options'}[key]


def flow_value(s, key, body):
    if key == 'business_types':
        require(any(row['value'] == 'outing' and row['label'] == '外出' for row in body), '流程业务目录正向为空')
    elif key == 'templates':
        row = next(row for row in body if row['id'] == s.rm_template)
        require(row['name'] == s.rm_prefix + '外出流程' and row['node_count'] == 2
                and row['status'] == 'published', '流程目录没有正常发布的有内容模板')
    elif key == 'template':
        require(body['id'] == s.rm_template and body['definition'] == definition(s.aid)
                and body['versions'][0]['published'] is True, '流程详情没有真实版本内容')
    elif key == 'designer_options':
        require({s.uid, s.aid} <= {row['id'] for row in body['users']}
                and s.rid in {row['id'] for row in body['roles']}
                and s.rm_position in {row['id'] for row in body['positions']}, '设计选项正向资源没有实际账号、角色和岗位')
        require(all(set(row) == {'id', 'username', 'display_name'} for row in body['users']), '设计账号选项暴露多余人事或权限字段')
        require(all(set(row) == {'id', 'name'} for row in body['roles'] + body['positions']), '设计角色或岗位选项暴露多余字段')
    no_account_secrets(body)


@pytest.mark.asyncio
@pytest.mark.parametrize('key', FLOW)
async def test_flow_catalogs_follow_read_write_roles_without_private_account_fields(flow_read_sources, key):
    s = flow_read_sources
    path = flow_route(s, key)
    before = await state(s)
    needed = 'flow:write' if key == 'designer_options' else 'flow:read'
    results = {}
    for mode, permissions, scope, visibility, expected in [
        ('explicit_function', [needed], 'company', {'flow:view_other_sensitive': {'approval': 'visible'}}, 200),
        ('self_scope_shared_catalog_hidden_sensitive', [needed], 'self', {}, 200),
        ('workflow_manager_reader', ['flow:read', 'flow:write'], 'company', {}, 200),
    ]:
        current = await reader(s, permissions, scope, visibility)
        response = await current.get(path)
        assert response.status_code == expected
        results[mode] = response.status_code
        no_account_secrets(response.json())
        flow_value(s, key, response.json())
        await unchanged(s, before)
    await unchanged(s, before)
    print('FLOW_REAL_GET_MATRIX ' + json.dumps(dict(endpoint=key, statuses=results,
        nonempty_resources=True, explicit_catalog_function=True, business_rows_unchanged=True)))
