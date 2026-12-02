"""只在明确启用新版画布的流程实例中登记和推进实际选中的待办。"""
from copy import deepcopy

from sqlalchemy import select

from app.api.deps import NotFound
from app.models.approval import FlowNodeInstance
from app.services.approval_canvas_layout import is_canvas_definition, selected_steps


def _progress(inst):
    state = inst.canvas_progress
    if not isinstance(state, dict) or state.get('version') != 2 or not isinstance(state.get('steps'), dict):
        raise NotFound('此申请缺少上次办理进度，请联系审批管理员核对。')
    return deepcopy(state)


def _round(row):
    return row.dedup_key.rsplit(':', 1)[-1]


def _check_group(steps, group):
    if not group:
        raise NotFound('没有找到本轮的审批待办，请刷新后核对。')
    key, turn = group[0].node_key, _round(group[0])
    if key not in steps or any(n.node_key != key or _round(n) != turn for n in group):
        raise NotFound('待办与本轮审批步骤不符，请刷新后核对。')
    return key, turn


def _save(inst, state):
    inst.canvas_progress = state
    inst.current_node_key = next((key for key in state['order']
                                  if state['steps'][key]['phase'] == 'waiting'), None)


def _set_current_phase(inst, group, phase):
    state = _progress(inst)
    key, turn = _check_group(state['steps'], group)
    step = state['steps'][key]
    if step.get('round') != turn or step['phase'] != 'waiting':
        raise NotFound('这组待办已经更新，请重新打开。')
    step['phase'] = phase
    if phase == 'done':
        step['last_human'] = [key]
    _save(inst, state)


def mark_canvas_group_reviewed(inst, group):
    _set_current_phase(inst, group, 'done')


def hold_canvas_group(inst, rejected_group):
    _set_current_phase(inst, rejected_group, 'held')


def reopen_canvas_groups(inst, reopened_groups):
    state = _progress(inst)
    for group in reopened_groups:
        key, turn = _check_group(state['steps'], group)
        state['steps'][key].update(phase='waiting', round=turn, last_human=[])
    _save(inst, state)


async def previous_approval_groups(db, inst, node, definition):
    if not is_canvas_definition(definition):
        return []
    state = _progress(inst)
    steps = state['steps']
    undergoing_review = set()
    for route in state.get('review_routes', []):
        undergoing_review.add(route['step'])
        undergoing_review.update(route['waiting'])
    key, turn = _check_group(steps, [node])
    if steps[key].get('round') != turn:
        raise NotFound('这不是当前轮次的待办，请重新打开。')
    result = []
    for prior in steps[key].get('previous', []):
        step = steps[prior]
        ready = step['phase'] == 'done' or (prior in undergoing_review and step['phase'] in ('waiting', 'held'))
        if not ready or not step.get('round'):
            raise NotFound('找不到可以重新办理的上一步，请联系审批管理员。')
        rows = (await db.scalars(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==inst.id,
            FlowNodeInstance.node_key==prior, FlowNodeInstance.dedup_key.endswith(':'+step['round']))
            .order_by(FlowNodeInstance.id))).all()
        if not rows:
            raise NotFound('上一步的实际审批记录不完整，请联系审批管理员。')
        result.append(rows)
    return result


async def advance_canvas(db, inst, nodes, start_key, variables, *, action_count):
    from app.services.approval_runtime import AdvanceResult, _advance_linear

    if start_key is None:
        state = {'version': 2, 'steps': selected_steps(nodes, variables)}
    else:
        state = _progress(inst)
        current = state['steps'].get(start_key, {})
        if current.get('phase') != 'waiting':
            raise NotFound('此步骤已办理或尚未开始，请刷新后核对。')
        current.update(phase='done', last_human=[start_key])
    from app.services.approval_template import _normalize_node
    definition = variables["_definition"]
    # 同一人出现在两条不同的审批路径上，两处均须按各自的步骤办理。
    step_variables = {**variables, "_definition": {**definition, "config": {
        **definition["config"], "auto_pass_approved": False}}}
    by_key = {n.get('id') or n.get('key'): _normalize_node(n, i) for i, n in enumerate(nodes)}
    steps = state['steps']
    aggregate = AdvanceResult()
    # 顺序在申请时已按所选分支固定。每一步只能由 new 进入 waiting 或 done。
    # 显式保留办理顺序，恢复后也按同一顺序找到可继续的步骤。
    if start_key is None:
        state['order'] = list(steps)
    for key in state['order']:
        step = steps[key]
        if step['phase'] != 'new' or any(steps[p]['phase'] != 'done' for p in step['needs']):
            continue
        previous = list(dict.fromkeys(k for p in step['needs'] for k in steps[p]['last_human']))
        step['previous'] = previous
        # 按单一步骤使用原有的选人、抄送、自动通过和会签逻辑。分支由本函数统一推进。
        part = await _advance_linear(db, inst, [by_key[key]], None, step_variables, action_count=action_count)
        aggregate.logs.extend(part.logs)
        if part.finished_status == 'terminated':
            aggregate.finished = True
            aggregate.finished_status = 'terminated'
            aggregate.empty_action_used = part.empty_action_used
            step['phase'] = 'terminated'
            await db.flush()
            for row in await db.scalars(select(FlowNodeInstance).where(
                    FlowNodeInstance.instance_id == inst.id, FlowNodeInstance.status == 'pending')):
                row.status = 'cancelled'
            for sibling in steps.values():
                if sibling['phase'] == 'waiting':
                    sibling['phase'] = 'cancelled'
            break
        if part.produced_todo:
            step.update(phase='waiting', round=str(action_count))
        else:
            step.update(phase='done', last_human=previous)
    _save(inst, state)
    if not aggregate.finished:
        waiting = [k for k in state['order'] if steps[k]['phase']=='waiting']
        if waiting:
            aggregate.produced_todo = True
            inst.current_node_key = waiting[0]
        elif all(s['phase']=='done' for s in steps.values()):
            aggregate.finished = True
            aggregate.finished_status = 'approved'
        else:
            raise NotFound('此流程的分支无法汇合，请联系审批管理员核对步骤。')
    return aggregate
