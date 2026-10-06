"""随机组卷引擎（纯函数，无 DB 依赖）。

对应 W7 验收门槛：**组卷分布均匀性测试通过**。

设计要点：
- 可复现：同一 seed 生成的试卷完全相同（审计与申诉追溯需要）。
  随机源是 random.Random(seed) 实例，不碰全局 random。
- 抽题规则：按题型 + 难度配额抽取；同一难度内随机洗牌。
- 池子不足时报错并说明缺什么（fail-closed，不出残缺试卷）。
- 均匀性：同一道题在大量不同 seed 下的被抽中概率应一致——
  用 random.Random 的 sample 保证无偏。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field


class PaperGenError(Exception):
    """组卷失败（题量不足等）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Question:
    """题库中的一道题。"""

    id: int
    question_type: str          # single / multi / true_false
    difficulty: int             # 1 / 2 / 3
    status: str = "active"


@dataclass
class PaperSpec:
    """组卷配额：题型 → 题量（可叠加难度要求）。"""

    # {question_type: {difficulty: count}}；difficulty 0 表示不限难度
    quotas: dict[str, dict[int, int]] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(
            count
            for by_diff in self.quotas.values()
            for count in by_diff.values()
        )


def generate_paper(
    questions: list[Question],
    spec: PaperSpec,
    seed: int,
) -> tuple[list[int], int]:
    """从题库抽题组卷。

    Returns:
        (题目 id 列表, seed)——seed 回传用于存档复现。

    Raises:
        PaperGenError: 某配额的可用题不足，说明缺哪个题型/难度、
            差多少，让出题人直接知道要补什么题。
    """
    if spec.total <= 0:
        raise PaperGenError("试卷配额为空：至少要指定一种题型的题量")

    usable = [q for q in questions if q.status == "active"]
    if not usable:
        raise PaperGenError("可用题库为空（无 active 状态的题目）")

    rng = random.Random(seed)
    picked: list[int] = []
    used: set[int] = set()

    # 固定遍历顺序保证同 seed 结果稳定（dict 顺序在规范内是确定的）
    for qtype in sorted(spec.quotas):
        for diff in sorted(spec.quotas[qtype]):
            need = spec.quotas[qtype][diff]
            if need <= 0:
                continue
            if diff == 0:
                pool = [
                    q for q in usable
                    if q.question_type == qtype and q.id not in used
                ]
            else:
                pool = [
                    q for q in usable
                    if q.question_type == qtype
                    and q.difficulty == diff
                    and q.id not in used
                ]
            if len(pool) < need:
                have = len(pool)
                raise PaperGenError(
                    f"题量不足：「{_type_label(qtype)}」"
                    f"{'全难度' if diff == 0 else f'难度{diff}'}"
                    f"需要 {need} 题，题库只有 {have} 题，还差 {need - have} 题。"
                    f"请先补充题库。"
                )
            chosen = rng.sample(pool, need)
            for q in chosen:
                picked.append(q.id)
                used.add(q.id)

    # 题目顺序也由 seed 决定（不同考生同 seed 也能对齐，主要服务于复现）
    rng.shuffle(picked)
    return picked, seed


def estimate_distribution(
    questions: list[Question],
    spec: PaperSpec,
    *,
    trials: int = 500,
) -> dict[int, int]:
    """统计均匀性：跑 N 个不同 seed，返回每道题被抽中的次数。

    用于测试与出题人自检：如果某题被抽中次数显著偏离均值，
    说明抽题逻辑有偏（或该题处在唯一满足配额的位置）。
    """
    counts: dict[int, int] = {q.id: 0 for q in questions}
    for i in range(trials):
        ids, _ = generate_paper(questions, spec, seed=1000 + i)
        for qid in ids:
            counts[qid] += 1
    return counts


_TYPE_LABELS = {
    "single": "单选题",
    "multi": "多选题",
    "true_false": "判断题",
}


def _type_label(qtype: str) -> str:
    return _TYPE_LABELS.get(qtype, qtype)
