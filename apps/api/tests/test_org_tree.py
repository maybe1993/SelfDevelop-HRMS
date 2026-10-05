"""部门树纯逻辑测试（INV-001：不得成环）。

不依赖数据库，可直接单元测试。
"""
from app.services.org_tree import (
    build_path,
    compute_level,
    would_create_cycle,
    subtree_paths,
)


class TestBuildPath:
    def test_root_has_own_id_in_path(self):
        assert build_path(1, None) == "/1/"

    def test_child_appends_to_parent_path(self):
        assert build_path(5, "/1/") == "/1/5/"

    def test_deep_chain(self):
        assert build_path(9, "/1/4/") == "/1/4/9/"


class TestComputeLevel:
    def test_root_is_level_1(self):
        assert compute_level(None) == 1

    def test_child_is_one_deeper(self):
        assert compute_level(1) == 2

    def test_deep(self):
        assert compute_level(4) == 5


class TestCycleDetection:
    """INV-001：部门树不得成环。"""

    def test_move_to_root_never_cycles(self):
        assert would_create_cycle(node_id=3, new_parent_id=None) is False

    def test_move_under_direct_child_would_cycle(self):
        # 1 -> 2 -> 3，把 1 移到 3 下面必然成环
        assert would_create_cycle(node_id=1, new_parent_id=3, descendants={1: {2, 3}}) is True

    def test_move_under_sibling_is_ok(self):
        # 1 的子节点是 2、3；把 2 移到 3 下面不成环
        assert would_create_cycle(node_id=2, new_parent_id=3, descendants={1: {2, 3}}) is False

    def test_self_parent_would_cycle(self):
        assert would_create_cycle(node_id=5, new_parent_id=5, descendants={}) is True

    def test_deep_descendant_would_cycle(self):
        assert would_create_cycle(node_id=1, new_parent_id=7, descendants={1: {2, 3, 7}}) is True

    def test_no_descendants_means_only_self_check(self):
        assert would_create_cycle(node_id=9, new_parent_id=9, descendants={}) is True


class TestSubtreePaths:
    def test_returns_paths_for_descendants(self):
        paths = subtree_paths(root_path="/1/", descendants=["/1/2/", "/1/3/"])
        assert paths == ["/1/", "/1/2/", "/1/3/"]

    def test_empty_descendants_returns_root_only(self):
        assert subtree_paths(root_path="/1/", descendants=[]) == ["/1/"]

    def test_filters_out_foreign_paths(self):
        """安全：不能因为 path 前缀相同就越权（防止 /1/ 匹配到 /10/）。"""
        paths = subtree_paths(root_path="/1/", descendants=["/1/2/", "/10/9/"])
        assert "/10/9/" not in paths