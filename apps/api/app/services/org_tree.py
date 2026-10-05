"""部门树纯逻辑（无数据库依赖）。

INV-001：部门树不得成环。
path 采用物化路径（/1/4/9/ 形式），便于一次查询取整棵子树。
"""
from __future__ import annotations

from collections.abc import Iterable


def build_path(node_id: int, parent_path: str | None) -> str:
    """构造物化路径。根节点为 /id/，子节点在父路径后追加自身 id。"""
    base = parent_path or "/"
    if not base.endswith("/"):
        base += "/"
    return f"{base}{node_id}/"


def compute_level(parent_level: int | None) -> int:
    """层级：根为 1，逐级加一。"""
    return 1 if parent_level is None else parent_level + 1


def would_create_cycle(
    node_id: int,
    new_parent_id: int | None,
    descendants: dict[int, Iterable[int]] | None = None,
) -> bool:
    """判断把 node 挂到 new_parent 下是否会成环。

    成环有两种情况：
    1. 挂到自己身上（自环）；
    2. 挂到自己的后代身上。

    descendants 形如 {节点: {其后代...}}，由调用方从数据库取出后传入。
    """
    if new_parent_id is None:
        return False
    if new_parent_id == node_id:
        return True
    if not descendants:
        return False
    return new_parent_id in set(descendants.get(node_id, ()))


def subtree_paths(root_path: str, descendants: Iterable[str]) -> list[str]:
    """汇总子树所有 path（含自身），用于一次性取出可见部门集合。

    安全要点：必须按 **路径分隔符** 边界匹配，不能用字符串前缀
    （否则 "/1/" 会错误匹配 "/10/"，导致越权可见）。
    """
    paths = [root_path]
    prefix = root_path if root_path.endswith("/") else root_path + "/"
    for path in descendants:
        if path != root_path and path.startswith(prefix):
            paths.append(path)
    return paths