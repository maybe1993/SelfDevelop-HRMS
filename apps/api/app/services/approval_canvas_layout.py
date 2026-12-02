"""明确设置的新画布按主线和各条件的分支步骤安排办理顺序。"""


def is_canvas_definition(definition):
    config = definition.get('config') if isinstance(definition, dict) else None
    return isinstance(config, dict) and type(config.get('routing_version')) is int and config['routing_version'] == 2


def branch_paths(node):
    branches = node.get('branches') or {}
    if 'cases' in branches:
        return [case.get('targets', []) for case in branches['cases']] + [branches.get('else', [])]
    return [branches.get('true', []), branches.get('false', [])]


def layout(nodes):
    """返回主线步骤，同一个步骤只能属于一条线路。"""
    nodes_by_key = {}
    children = {}
    parents = {}
    for node in nodes:
        key = node.get('id') or node.get('key')
        if not isinstance(key, str) or not key.strip() or len(key)>64:
            raise ValueError('有步骤缺少有效编号，请重新保存该步骤。')
        if key in nodes_by_key:
            raise ValueError('有两个步骤的编号重复，请重新保存。')
        nodes_by_key[key] = node
        children[key] = []
        if node['type'] == 'condition':
            for targets in branch_paths(node):
                for target in targets:
                    if target in parents:
                        raise ValueError('有步骤被多处分支重复使用。共同办理的步骤请放到分支汇合后的主线上。')
                    parents[target] = key
                    children[key].append(target)
    if parents.keys() - nodes_by_key.keys():
        raise ValueError('流程指向不存在的步骤，请重新选择后续步骤。')
    roots = [key for key in nodes_by_key if key not in parents]
    queue = roots.copy()
    reached = 0
    while queue:
        key = queue.pop()
        reached += 1
        queue.extend(children[key])
    if reached != len(nodes_by_key):
        raise ValueError('分支回到了自身或上级步骤，请去掉循环。')
    return roots, nodes_by_key


def selected_steps(nodes, variables):
    """在一轮申请的固定表单上评估条件；每个待办只等待实际命中线路中的前驱。"""
    from app.api.deps import NotFound
    from app.services.expr import ExpressionError, evaluate_condition_strict

    condition_values = {**variables, "true": True, "false": False}

    def selected(node):
        branches = node.get('branches') or {}
        try:
            if 'cases' in branches:
                found = []
                for case in branches['cases']:
                    if evaluate_condition_strict(case['expr'], condition_values):
                        found.append(case.get('targets', []))
                        if not branches.get('parallel'):
                            break
                return found or [branches.get('else', [])]
            yes = evaluate_condition_strict(node['condition']['expr'], condition_values)
            return [branches.get('true' if yes else 'false', [])]
        except (ExpressionError, ArithmeticError, TypeError, ValueError, IndexError) as exc:
            raise NotFound(f"无法判断「{node['name']}」的条件，请核对申请内容和流程设置。") from exc
    roots, by_key = layout(nodes)
    result = {}

    def path(keys, previous):
        for key in keys:
            node = by_key[key]
            if node['type'] == 'end':
                break
            if node['type'] == 'condition':
                groups = selected(node)
                ends = [end for target in groups for end in path(target,previous)]
                if ends:
                    previous = list(dict.fromkeys(ends))
                continue
            result[key] = {'needs': previous, 'phase': 'new', 'last_human': []}
            previous = [key]
        return previous

    path(roots, [])
    return result
