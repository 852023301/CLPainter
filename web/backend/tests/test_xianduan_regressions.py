"""缠论线段端点回归。

用例清单在 ``regression_cases.py``，本文件只负责执行 segment 级案例。
数据来源是 ``dump/curated`` 缓存，和前端实际读取的结果保持一致。
"""

from dataclasses import replace
from pathlib import Path

import pytest

from CLPainter.web.backend.app.toolbox.datacube import (
    CACHE_DUMP_DIR,
    _DataCache,
    load_data_cache_pickle,
    load_raw_data,
    settings,
)
from CLPainter.web.backend.tests.regression_cases import SEGMENT_CASES, matches_expected_rows

CACHE_ROOT = Path(CACHE_DUMP_DIR)


def _segment_rows(cache) -> list[tuple]:
    return [
        (
            str(segment.start_time.date()),
            str(segment.end_time.date()),
            type(segment).__name__,
            segment.is_up(),
        )
        for segment in (cache.xian_duan_list or [])
    ]


def _assert_match(actual: list[tuple], case) -> None:
    expected = case.expected
    if case.match == "contains_range":
        assert matches_expected_rows(actual, case), f"{case.case_id}: 没有同方向线段完整覆盖区间 {expected}"
        return
    if case.match == "contains":
        assert expected in actual, f"{case.case_id}: 未找到期望线段 {expected}"
        return
    if case.match == "endpoint":
        assert any(
            start == expected or end == expected
            for start, end, _type_name, _is_up in actual
        ), f"{case.case_id}: 端点 {expected} 不在任何线段上"
        return

    expected = tuple(expected)
    if case.match == "full":
        assert matches_expected_rows(actual, case), f"{case.case_id}: 线段列表不匹配"
    elif case.match == "prefix":
        assert matches_expected_rows(actual[: len(expected)], case), f"{case.case_id}: 前 {len(expected)} 条线段不匹配"
    elif case.match == "suffix":
        assert matches_expected_rows(actual[-len(expected) :], case), f"{case.case_id}: 后 {len(expected)} 条线段不匹配"
    else:
        raise AssertionError(f"{case.case_id}: 未知 match 模式 {case.match}")


@pytest.mark.parametrize("case", SEGMENT_CASES, ids=lambda case: case.case_id)
@pytest.mark.usefixtures("require_curated_data")
def test_segment_regression(case):
    cache = load_data_cache_pickle(case.symbol, case.frequency, 'market=cn', case.asset_class, CACHE_ROOT)
    if case.case_id == 'S29-001296SZ':
        # Live tails move. Always detect stale or inconsistent caches independently of the historical oracle.
        source = Path(settings.DATA_DIR) / case.frequency / 'market=cn' / case.asset_class / (case.symbol + '.pkl')
        assert cache.raw_data == load_raw_data(source)
        rebuilt = _DataCache(source, reference_xian_duan_list=cache.reference_xian_duan_list)
        from CLPainter.web.backend.scripts.validation.check_xianduan_invariants import _check_segment_extremes
        from CLPainter.web.backend.scripts.validation.snapshot_structures import canonical_xianduan
        from CLPainter.web.backend.app.toolbox.xianduan import _validate_xianduan_structure

        assert list(map(canonical_xianduan, cache.xian_duan_list)) == list(map(canonical_xianduan, rebuilt.xian_duan_list))
        assert len(cache.xian_duan_list) >= 2
        _validate_xianduan_structure(cache.xian_duan_list, cache.bi_list)
        for segment in cache.xian_duan_list[-2:]:
            assert not _check_segment_extremes(segment, cache.bi_list)
        as_of = str(cache.raw_data[-1][0])[:10]
        if as_of in ('2026-11-26', '2026-11-27'):
            case = _s29_after_break(case)
        elif as_of > '2026-11-27':
            # No static geometric oracle for later bars. The frozen tests below
            # still require BOTH historical partitions, regardless of this date.
            return
    _assert_match(_segment_rows(cache), case)


def _s29_after_break(case):
    return replace(case, last_end_at_least=False, expected=(
        ('2025-04-09', '2025-11-26', 'XianDuan', True),
        ('2025-11-26', '2026-11-26', 'FakeXianDuanLast', False),
    ))


@pytest.mark.parametrize('as_of,broken', [('2026-11-25', False), ('2026-11-26', True), ('2026-11-27', True)])
def test_s29_only_revises_tail_after_july_low_breaks(as_of, broken, replay_source, monkeypatch):
    from CLPainter.web.backend.tests.regression_cases import STRICT_SEGMENT_CASES

    monkeypatch.setattr(settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    case = next(c for c in STRICT_SEGMENT_CASES if c.case_id == 'S29-001296SZ')
    cache = _DataCache(replay_source(case.symbol, '1day', as_of))
    assert cache.bi_list[67].end_price == 15.09
    assert (min(b.end_price for b in cache.bi_list[68:] if b.is_down()) < 15.09) == broken
    _assert_match(_segment_rows(cache), _s29_after_break(case) if broken else case)


def test_segment_cases_have_unique_ids():
    ids = [case.case_id for case in SEGMENT_CASES]
    assert len(ids) == len(set(ids))


def test_segment_cases_cover_expected_document_ids():
    ids = {case.case_id.split("-", 1)[0] for case in SEGMENT_CASES}
    assert {
        "S1",
        "S3",
        "S4",
        "S5",
        "S6",
        "S7",
        "S8",
        "S9",
        "S10",
        "S11",
        "S13",
        "S24",
        "S25",
        "S26",
        "S27",
        "S28",
    }.issubset(ids)
