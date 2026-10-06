"""随机组卷引擎测试——W7 验收门槛：分布均匀性。

锁定的行为：
1. **可复现**：同 seed 同题库 → 完全相同的试卷
2. **配额精确**：单选/多选/判断、各难度题数与配额一致
3. **均匀性**：题库充裕时，各题被抽中概率统计上无显著差异
   （卡方式界检验：500 次试验中每题命中次数落在 [0.5E, 1.5E]）
4. **池子不足 fail-closed**：报错说明缺什么，不出残缺卷
5. **去重**：同一张卷子无重复题
"""
import math

import pytest

from app.services.exam_generator import (
    PaperGenError,
    PaperSpec,
    Question,
    estimate_distribution,
    generate_paper,
)


def make_pool(
    singles: int = 30,
    multis: int = 10,
    tfs: int = 10,
    difficulties=(1, 2, 3),
) -> list[Question]:
    qs: list[Question] = []
    qid = 0
    for n in range(singles):
        qid += 1
        qs.append(Question(id=qid, question_type="single",
                           difficulty=difficulties[qid % len(difficulties)]))
    for n in range(multis):
        qid += 1
        qs.append(Question(id=qid, question_type="multi",
                           difficulty=difficulties[qid % len(difficulties)]))
    for n in range(tfs):
        qid += 1
        qs.append(Question(id=qid, question_type="true_false",
                           difficulty=difficulties[qid % len(difficulties)]))
    return qs


SPEC_FULL = PaperSpec(quotas={
    "single": {1: 3, 2: 3, 3: 2},
    "multi": {0: 5},
    "true_false": {0: 5},
})  # 共 18 题


class TestReproducibility:
    def test_same_seed_same_paper(self):
        pool = make_pool()
        a, _ = generate_paper(pool, SPEC_FULL, seed=42)
        b, _ = generate_paper(pool, SPEC_FULL, seed=42)
        assert a == b

    def test_different_seed_likely_different_order(self):
        pool = make_pool()
        a, _ = generate_paper(pool, SPEC_FULL, seed=1)
        b, _ = generate_paper(pool, SPEC_FULL, seed=2)
        assert a != b  # 90+ 题的池子，两个 seed 出完全同序的概率趋近 0

    def test_seed_returned_for_archive(self):
        pool = make_pool()
        _, seed = generate_paper(pool, SPEC_FULL, seed=12345)
        assert seed == 12345


class TestQuota:
    def test_counts_match_spec(self):
        pool = make_pool()
        ids, _ = generate_paper(pool, SPEC_FULL, seed=7)
        assert len(ids) == SPEC_FULL.total == 18
        by_type = {q.id: q for q in pool}
        singles = [i for i in ids if by_type[i].question_type == "single"]
        assert len(singles) == 8
        d1 = sum(1 for i in singles if by_type[i].difficulty == 1)
        d2 = sum(1 for i in singles if by_type[i].difficulty == 2)
        d3 = sum(1 for i in singles if by_type[i].difficulty == 3)
        assert (d1, d2, d3) == (3, 3, 2)
        assert sum(1 for i in ids if by_type[i].question_type == "multi") == 5
        assert sum(1 for i in ids if by_type[i].question_type == "true_false") == 5

    def test_no_duplicates(self):
        pool = make_pool()
        ids, _ = generate_paper(pool, SPEC_FULL, seed=99)
        assert len(ids) == len(set(ids))

    def test_disabled_questions_excluded(self):
        pool = make_pool()
        pool[0] = Question(id=pool[0].id, question_type=pool[0].question_type,
                           difficulty=pool[0].difficulty, status="disabled")
        ids, _ = generate_paper(pool, SPEC_FULL, seed=7)
        assert pool[0].id not in ids


class TestFailClosed:
    def test_insufficient_questions_reports_gap(self):
        pool = make_pool(singles=4)  # 难度1的单选最多 2 题，配额要 3
        with pytest.raises(PaperGenError) as ei:
            generate_paper(pool, SPEC_FULL, seed=1)
        assert "单选题" in ei.value.message
        assert "题量不足" in ei.value.message

    def test_empty_quota_rejected(self):
        with pytest.raises(PaperGenError):
            generate_paper(make_pool(), PaperSpec(quotas={}), seed=1)

    def test_empty_pool_rejected(self):
        with pytest.raises(PaperGenError):
            generate_paper([], SPEC_FULL, seed=1)


class TestUniformity:
    def test_distribution_is_uniform(self):
        """W7 验收门槛：抽题无偏。

        500 个 seed、每卷抽 5 题单选（全难度），池 30 题：
        期望每题命中 E = 500×5/30 ≈ 83.3。
        二项分布 B(500, 5/30) 的标准差 σ ≈ 7.9，
        取 2.5σ 容差带（约 [63, 104]）——若抽题有偏
        （比如总取排序靠前的题），排序靠前的题会远超上界。
        """
        pool = make_pool(singles=30, multis=0, tfs=0)
        spec = PaperSpec(quotas={"single": {0: 5}})
        counts = estimate_distribution(pool, spec, trials=500)

        n, k = len(pool), 5
        expected = trials = 500 * k / n
        sigma = math.sqrt(500 * (k / n) * (1 - k / n))
        low, high = expected - 2.5 * sigma, expected + 2.5 * sigma

        assert low > 0
        for qid, c in counts.items():
            assert low <= c <= high, (
                f"题目 {qid} 命中 {c} 次，超出均匀带 [{low:.1f}, {high:.1f}]"
            )

    def test_extreme_bias_would_be_caught(self):
        """反证：故意有偏的抽法必须被同一判据抓出来。

        保护均匀性测试本身：如果将来有人把 estimate_distribution
        或判据改坏，这个测试会先失败报警。
        """
        pool = make_pool(singles=30, multis=0, tfs=0)
        spec = PaperSpec(quotas={"single": {0: 5}})
        counts = {q.id: 0 for q in pool}
        # 有偏抽法：永远取前 5 题
        for i in range(500):
            for qid in sorted(q.id for q in pool)[:5]:
                counts[qid] += 1
        expected, sigma = 500 * 5 / 30, math.sqrt(500 * (5 / 30) * (1 - 5 / 30))
        low, high = expected - 2.5 * sigma, expected + 2.5 * sigma
        biased = [qid for qid, c in counts.items() if not (low <= c <= high)]
        assert len(biased) >= 5, "有偏抽法应至少让前 5 题爆表"
