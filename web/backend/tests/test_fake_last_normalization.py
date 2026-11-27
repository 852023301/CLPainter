"""Strict final role checks for provisional first, interior and last segments."""

import runpy
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from CLPainter.web.backend.app.toolbox import datacube as dc
from CLPainter.web.backend.app.toolbox import xianduan as xd
from CLPainter.web.backend.app.toolbox.segment_roles import finalize_segment_roles
from CLPainter.web.backend.app.toolbox.tezhengxulie import (
    TeZhengXuLie,
    TeZhengXuLieCategory,
    TeZhengXuLieType,
)
from CLPainter.web.backend.scripts.validation import check_xianduan_invariants as audit


def components(prices=None):
    prices = prices or [10, 14, 12, 20, 16, 18, 11, 16, 14, 19, 15, 17, 12]
    bis = []
    for index, (start, end) in enumerate(pairwise(prices)):
        up = end > start
        bis.append(SimpleNamespace(
            start_idx=index, end_idx=index + 1,
            start_time=pd.Timestamp('2024-01-01') + pd.Timedelta(days=index),
            end_time=pd.Timestamp('2024-01-02') + pd.Timedelta(days=index),
            start_price=float(start), end_price=float(end),
            high_price=float(max(start, end)), low_price=float(min(start, end)),
            is_up=lambda up=up: up, is_down=lambda up=up: not up,
        ))
    features = [feature(bis, index) for index in (0, 3, 6, 9)]
    fakes = [xd._make_fake_last(bis, index, index + 2, bis[index].is_up()) for index in (0, 3, 6)]
    return bis, features, fakes


def feature(bis, index):
    return TeZhengXuLie(
        type=TeZhengXuLieType.DI if bis[index].is_up() else TeZhengXuLieType.DING,
        bi_list=[bis[max(0, index - 2)], bis[index], bis[index + 2]],
        bi_idx_list=[max(0, index - 2), index, index + 2],
    )


def signature(segment):
    return (segment.start_time, segment.end_time, segment.start_price, segment.end_price,
            segment.start_idx, segment.end_idx, segment.start_bi_idx, segment.end_bi_idx,
            segment.xianduan_type)


def test_multiple_promotable_fakes_stop_when_one_last_remains_without_mutating_input():
    bis, features, fakes = components()
    before = [signature(segment) for segment in fakes]
    result = finalize_segment_roles(fakes, features, bis)
    assert [type(segment) for segment in result] == [xd.XianDuan, xd.XianDuan, xd.FakeXianDuanLast]
    assert all(segment.is_finished for segment in result[:-1])
    assert result[-1] is fakes[-1]
    assert [signature(segment) for segment in result] == before
    assert all(type(segment) is xd.FakeXianDuanLast for segment in fakes)
    assert [signature(segment) for segment in fakes] == before


@pytest.mark.parametrize('real_suffix', [False, True])
def test_unconfirmed_tail_may_stop_but_cannot_delete_a_real_suffix(real_suffix):
    bis, features, fakes = components([10, 14, 12, 20, 16, 18, 11, 16, 14, 19, 15, 17, 12, 16, 14, 18])
    segments = list(fakes)
    if real_suffix:
        segments.append(xd.XianDuan.from_tzxl(features[3], feature(bis, 12), bis))
        with pytest.raises(ValueError, match="No confirmed partition"):
            finalize_segment_roles(segments, features[:2], bis)
        return
    result = finalize_segment_roles(segments, features[:2], bis)
    assert len(result) == 2
    assert type(result[0]) is xd.XianDuan and result[0].is_finished
    assert result[1] is fakes[1]


def test_no_confirmation_leaves_only_the_actual_tail():
    bis, _features, fakes = components()
    assert finalize_segment_roles(fakes, [], bis) == fakes[-1:]


def test_last_unpromotable_fake_is_preserved_after_earlier_promotions():
    bis, features, fakes = components()
    result = finalize_segment_roles(fakes, features[:-1], bis)
    assert [type(segment) for segment in result] == [xd.XianDuan, xd.XianDuan, xd.FakeXianDuanLast]
    assert result[-1] is fakes[-1]
    assert finalize_segment_roles(result, features[:-1], bis) == result


def test_second_category_failure_is_not_bypassed_by_promotion():
    bis, features, fakes = components([10, 20, 12, 18, 14, 16, 11, 16, 14, 19, 15, 17, 12])
    features[0].category = TeZhengXuLieCategory.Second
    candidate = xd.XianDuan.from_tzxl(features[0], features[1], bis)
    assert candidate.has_enough_bi() and not candidate.is_fanbao()
    assert candidate.is_second_bi_contain_first_bi() and not candidate.is_finished
    assert finalize_segment_roles(fakes, features, bis) == fakes[-1:]


def test_pipeline_normalizes_after_the_last_split_producer(monkeypatch):
    bis, features, fakes = components()
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc, 'reconcile_first_segments', lambda segments, *args: segments)
    monkeypatch.setattr(dc, 'promote_secondary_fakes', lambda segments, *args: segments)
    monkeypatch.setattr(dc, 'apply_confirmed_splits', lambda segments, *args: segments)
    monkeypatch.setattr(dc, 'search_legal_splits', lambda segments, *args: fakes)
    result = dc.postprocess_xian_duan([], None, features[:-1], bis, symbol='TEST', frequency='freq=1day')
    assert [type(segment) for segment in result] == [xd.XianDuan, xd.XianDuan, xd.FakeXianDuanLast]
    assert [segment.idx for segment in result] == list(range(len(result)))


@pytest.mark.parametrize('field', ['start_idx', 'end_idx', 'start_price', 'end_price'])
def test_promotion_never_silently_moves_a_fake_endpoint(field):
    bis, features, fakes = components()
    setattr(fakes[0], field, getattr(fakes[0], field) + 1)
    before = signature(fakes[0])
    result = finalize_segment_roles(fakes, features, bis)
    assert [type(s) for s in result] == [xd.XianDuan, xd.FakeXianDuanLast]
    assert [signature(s) for s in result] == [signature(s) for s in fakes[1:]]
    assert signature(fakes[0]) == before


def test_fanbao_prevents_promotion_even_with_both_boundaries():
    bis, features, fakes = components([10, 14, 12, 20, 16, 18, 9, 16, 14, 19, 15, 17, 12])
    candidate = xd.XianDuan.from_tzxl(features[0], features[1], bis)
    assert candidate.is_fanbao() and not candidate.is_finished
    result = finalize_segment_roles(fakes, features, bis)
    assert [type(s) for s in result] == [xd.XianDuan, xd.FakeXianDuanLast]
    assert [signature(s) for s in result] == [signature(s) for s in fakes[1:]]


def test_fewer_than_three_bis_cannot_be_promoted():
    bis, features, fakes = components()
    fake = xd._make_fake_last(bis, 0, 0, True)
    assert finalize_segment_roles([fake, fakes[1]], [features[0], feature(bis, 1)], bis) == [fakes[1]]


def test_changed_bi_coverage_cannot_be_promoted():
    bis, features, fakes = components()
    fakes[0].end_bi_idx -= 1
    result = finalize_segment_roles(fakes, features, bis)
    assert [type(s) for s in result] == [xd.XianDuan, xd.FakeXianDuanLast]
    assert [signature(s) for s in result] == [signature(s) for s in fakes[1:]]


def test_no_fake_last_preserves_real_and_fake_first_objects():
    bis, features, _fakes = components()
    first = xd._make_fake_first(bis, 0, 2, True, features[1])
    real = xd.XianDuan.from_tzxl(features[1], features[2], bis)
    segments = [first, real]
    result = finalize_segment_roles(segments, features, bis)
    assert all(before is after for before, after in zip(segments, result))
    assert finalize_segment_roles([], features, bis) == []


def test_fake_first_still_promotes_from_right_to_left():
    bis, features, _fakes = components()
    firsts = [xd._make_fake_first(bis, index, index + 2, bis[index].is_up(), features[index // 3 + 1])
              for index in (0, 3, 6)]
    result = xd.promote_secondary_fakes(firsts, features[1:], bis)
    assert [type(segment) for segment in result] == [xd.FakeXianDuanFirst, xd.XianDuan, xd.XianDuan]
    assert result[0] is firsts[0]


def test_disabled_flag_preserves_the_legacy_pipeline(monkeypatch):
    bis, features, fakes = components()
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH', False)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', False)
    result = dc.postprocess_xian_duan(fakes, None, features, bis)
    assert all(before is after for before, after in zip(fakes, result))
    assert all(type(segment) is xd.FakeXianDuanLast for segment in result)


def test_strict_roles_default_on_and_allow_explicit_opt_out(tmp_path, monkeypatch):
    import dotenv
    monkeypatch.delenv('ENABLE_XIANDUAN_STRICT_FAKE_ROLES', raising=False)
    monkeypatch.setattr(dotenv, 'load_dotenv', lambda **kwargs: None)
    monkeypatch.chdir(tmp_path)
    path = Path(dc.__file__).resolve().parents[1] / '_config' / 'settings.py'
    namespace = runpy.run_path(str(path))
    assert namespace['settings'].ENABLE_XIANDUAN_STRICT_FAKE_ROLES is True
    monkeypatch.setenv('ENABLE_XIANDUAN_STRICT_FAKE_ROLES', '0')
    assert namespace['Settings'](_env_file=None).ENABLE_XIANDUAN_STRICT_FAKE_ROLES is False


@pytest.mark.parametrize('count', [2, 3])
def test_cache_audit_reports_multiple_fake_lasts(monkeypatch, count):
    bis, _features, fakes = components()
    cache = SimpleNamespace(xian_duan_list=fakes[:count], bi_list=bis)
    monkeypatch.setattr(audit, 'load_data_cache_pickle', lambda *args: cache)
    root = Path('/synthetic-cache')
    result = audit.check_cache(root / 'freq=1day/market=cn/asset_class=stock/TEST.pkl', root)
    assert [i for code, i in result['errors'] if code == 'fake_last_not_terminal'] == list(range(count - 1))


def test_cache_audit_rejects_even_one_nonterminal_last(monkeypatch):
    bis, features, fakes = components()
    real = xd.XianDuan.from_tzxl(features[1], features[2], bis)
    cache = SimpleNamespace(xian_duan_list=[fakes[0], real], bi_list=bis)
    monkeypatch.setattr(audit, 'load_data_cache_pickle', lambda *args: cache)
    root = Path('/synthetic-cache')
    result = audit.check_cache(root / 'freq=1day/market=cn/asset_class=stock/TEST.pkl', root)
    assert ('fake_last_not_terminal', 0) in result['errors']
    assert not any(code == 'multiple_fake_last' for code, _index in result['errors'])


def test_candidate_acceptance_never_expects_multiple_fake_lasts():
    from CLPainter.web.backend.tests.regression_cases import STRICT_SEGMENT_CASES
    for case in STRICT_SEGMENT_CASES:
        if case.match not in {'full', 'suffix'}:
            continue
        fake_positions = [index for index, row in enumerate(case.expected) if row[2] == 'FakeXianDuanLast']
        assert fake_positions in ([], [len(case.expected) - 1]), case.case_id
    assert {'S29-001296SZ', 'S29-300477SZ'} <= {case.case_id for case in STRICT_SEGMENT_CASES}


@pytest.mark.parametrize('up', [True, False])
@pytest.mark.parametrize('bad_boundary', ['start', 'end'])
def test_finished_flag_alone_cannot_promote_a_nonextreme_segment(up, bad_boundary):
    prices = ([10, 14, 12, 8, 11, 13, 12, 20, 16, 18, 15, 17, 16]
              if bad_boundary == 'start' else
              [10, 25, 12, 16, 11, 13, 12, 20, 16, 18, 15, 17, 16])
    if not up:
        prices = [100 - value for value in prices]
    bis, _features, _fakes = components(prices)
    features = [feature(bis, 0), feature(bis, 7)]
    fake = xd._make_fake_last(bis, 0, 6, up)
    later = xd._make_fake_last(bis, 7, 9, not up)
    candidate = xd._try_promote_fake(fake, features, bis)
    assert candidate is not None and candidate.is_finished
    assert not candidate.is_fanbao()
    result = finalize_segment_roles([fake, later], features, bis)
    assert result == [later] and result[0] is later


@pytest.mark.parametrize('mode', ['single-last', 'single-first', 'one-each', 'single-nonterminal-last'])
def test_only_legitimate_boundaries_are_exempt(monkeypatch, mode):
    bis, features, fakes = components()
    first = xd._make_fake_first(bis, 0, 2, True, features[1])
    real = xd.XianDuan.from_tzxl(features[1], features[2], bis)
    choices = {
        'single-last': [fakes[0]],
        'single-first': [first],
        'one-each': [first, fakes[1]],
        'single-nonterminal-last': [fakes[0], real],
    }
    segments = choices[mode]
    def forbidden(*args):
        raise AssertionError('An exempt structure must not be inspected for extra promotion')
    monkeypatch.setattr(xd, '_try_promote_fake', forbidden)
    result = finalize_segment_roles(segments, features, bis)
    if mode == 'single-nonterminal-last':
        assert [type(s) for s in result] == [xd.XianDuan, xd.XianDuan]
        assert signature(result[0]) == signature(fakes[0]) and result[1] is real
    else:
        assert result is segments


def test_last_remaining_fake_is_not_checked_even_if_promotable(monkeypatch):
    bis, features, fakes = components()
    original = xd.XianDuan.from_tzxl
    checked = []
    def record(left, right, bis):
        checked.append(left.mid_bi_idx)
        return original(left, right, bis)
    monkeypatch.setattr(xd.XianDuan, 'from_tzxl', staticmethod(record))
    result = finalize_segment_roles(fakes, features, bis)
    assert checked == [s.start_bi_idx for s in fakes[:-1]]
    assert result[-1] is fakes[-1]


def test_last_fake_before_a_real_suffix_must_also_be_confirmed():
    bis, features, fakes = components()
    suffix = xd.XianDuan.from_tzxl(features[2], features[3], bis)
    segments = [fakes[0], fakes[1], suffix]
    with pytest.raises(ValueError, match="No confirmed partition"):
        finalize_segment_roles(segments, features[:2], bis)
    result = finalize_segment_roles(segments, features, bis)
    assert all(type(segment) is xd.XianDuan and segment.is_finished for segment in result)
    assert [signature(s) for s in result] == [signature(s) for s in segments] and result[2] is suffix


def test_internal_first_is_confirmed_without_discarding_the_real_prefix(monkeypatch):
    bis, features, _ = components()
    left = xd.XianDuan.from_tzxl(features[0], features[1], bis)
    middle = xd._make_fake_first(bis, 3, 5, False, features[2])
    right = xd.XianDuan.from_tzxl(features[2], features[3], bis)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH', False)
    def leading_only(values, *args):
        assert not values, 'The legacy normalizer must not see the real prefix and internal First'
        return values
    monkeypatch.setattr(dc, 'promote_secondary_fakes', leading_only)
    out = dc.postprocess_xian_duan([left, middle, right], None, features, bis)
    assert [signature(s) for s in out] == [signature(s) for s in (left, middle, right)]
    assert all(type(s) is xd.XianDuan and s.is_finished for s in out)
    assert type(middle) is xd.FakeXianDuanFirst
