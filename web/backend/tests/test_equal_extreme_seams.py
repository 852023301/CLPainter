"""Equal-price feature ties are decided by two confirmed segments, not by date alone."""
from types import SimpleNamespace

import pandas as pd
import pytest

from CLPainter.web.backend.app.toolbox import datacube as dc, xianduan as xd, tezhengxulie as tx
from CLPainter.web.backend.app.toolbox.equal_extreme_seams import resolve_equal_extreme_seams


def test_greatstar_local_seam(monkeypatch, require_raw_data):
    path = require_raw_data / 'freq=1day/market=cn/asset_class=stock/002444SZ.pkl'
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_EQUAL_EXTREME_SEAMS', True)
    cache = dc._DataCache(path)
    cache.ensure_loaded()
    spans = [(s.start_bi_idx, s.end_bi_idx) for s in cache.xian_duan_list if isinstance(s, xd.XianDuan)]
    at = spans.index((81, 87))
    assert spans[at:at + 6] == [(81, 87), (88, 92), (93, 97), (98, 102), (103, 107), (108, 152)]

    boundary = next(f for f in cache._te_zheng_xu_lie if f.mid_bi_idx == 93)
    assert boundary.bi_idx_list == [91, 93, 95] and not any(f.mid_bi_idx == 89 for f in cache._te_zheng_xu_lie)
    assert cache._te_zheng_xu_lie[boundary.idx] is boundary
    for s in cache.xian_duan_list:
        if s.end_bi_idx == 92:
            assert s.right_tzxl is boundary and s.is_finished
        if s.start_bi_idx == 93:
            assert s.left_tzxl is boundary and s.is_finished
    again = dc._DataCache(path, reference_xian_duan_list=cache.xian_duan_list)
    again.ensure_loaded()
    assert [(type(s), s.start_time, s.end_time) for s in again.xian_duan_list] == [
        (type(s), s.start_time, s.end_time) for s in cache.xian_duan_list
    ]
    # No use of the November 20 confirmation when replaying only through pen 94.
    for limit, expected in [(95, False), (96, True)]:
        groups = {}
        fs = tx.generate_te_zheng_xu_lie(cache.bi_list[:limit], equal_extremes=groups)
        assert all(f.right_bi_idx < limit for f in fs)
        assert any(f.mid_bi_idx == 93 for group in groups.values() for f in group) is expected
    # The other outside anchor (top 98) requires pen 100; a visible bottom alone is not a signal for both legs.
    for limit, expected in [(100, False), (101, True)]:
        fs = tx.generate_te_zheng_xu_lie(cache.bi_list[:limit])
        assert any(f.mid_bi_idx == 98 for f in fs) is expected
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_EQUAL_EXTREME_SEAMS', False)
    baseline = dc._DataCache(path)
    baseline.ensure_loaded()
    assert (88, 152) in [(s.start_bi_idx, s.end_bi_idx) for s in baseline.xian_duan_list]
    assert any(f.mid_bi_idx == 89 for f in baseline._te_zheng_xu_lie)


def components(mirror=False, near=False):
    values = [18, 12, 20, 13, 19, 10, 14, 12, 15, 10.00001 if near else 10, 16, 12, 18, 14, 21, 12, 18, 13]
    if mirror:
        values = [40 - price for price in values]
    bis = []
    for i, (a, b) in enumerate(zip(values, values[1:])):
        up = b > a
        bis.append(SimpleNamespace(start_idx=i, end_idx=i + 1, start_price=a, end_price=b,
                                   start_time=pd.Timestamp('2024-01-01') + pd.Timedelta(days=i),
                                   end_time=pd.Timestamp('2024-01-02') + pd.Timedelta(days=i),
                                   low_price=min(a, b), high_price=max(a, b),
                                   is_up=lambda u=up: u, is_down=lambda u=up: not u))
    def feature(i):
        return tx.TeZhengXuLie(type=tx.TeZhengXuLieType.DI if bis[i].is_up() else tx.TeZhengXuLieType.DING,
                               bi_list=[bis[i - 2], bis[i], bis[i + 2]], bi_idx_list=[i - 2, i, i + 2])
    return bis, feature


@pytest.mark.parametrize('mirror', [False, True], ids=['bottom', 'top'])
@pytest.mark.parametrize('outer,seam,expected', [((4, 14), 5, 9), ((2, 14), 5, 5),
                                                 ((2, 14), 9, 9), ((4, 10), 5, None)])
def test_unique_both_or_neither(mirror, outer, seam, expected):
    bis, f = components(mirror)
    start, end = outer
    rows = [xd._make_fake_last(bis, a, b - 1, bis[a].is_up()) for a, b in [(start, seam), (seam, end)]]
    groups = {}
    fs = tx._filter_extreme_sequences([f(start), f(5), f(9), f(end)], groups)
    assert [t.mid_bi_idx for t in groups[5]] == [5, 9]
    result, selected = resolve_equal_extreme_seams(rows, fs, bis, groups)
    if expected is None or expected == seam == 5:
        assert result is rows and selected is fs  # no forced split, preserve strict default for this input
    else:
        assert [(s.start_bi_idx, s.end_bi_idx + 1) for s in result] == [(start, expected), (expected, end)]
        assert all(type(s) is xd.XianDuan and s.is_finished for s in result)
        assert selected[1] is result[0].right_tzxl is result[1].left_tzxl
        assert fs[1].mid_bi_idx == 5 and selected[1].mid_bi_idx == expected


def test_both_valid_keep_confirmed_reference_only_if_same_outer_geometry():
    bis, f = components()
    groups = {}
    fs = tx._filter_extreme_sequences([f(2), f(5), f(9), f(14)], groups)
    def pair(mid):
        return [xd.XianDuan.from_tzxl(f(a), f(b), bis) for a, b in [(2, mid), (mid, 14)]]
    rows, prev = pair(5), pair(9)
    result, selected = resolve_equal_extreme_seams(rows, fs, bis, groups, prev)
    assert selected[1].mid_bi_idx == result[1].start_bi_idx == 9
    prev[0].start_time -= pd.Timedelta(days=1)
    result, selected = resolve_equal_extreme_seams(rows, fs, bis, groups, prev)
    assert result is rows and selected is fs


@pytest.mark.parametrize('mirror', [False, True])
def test_near_equal_is_not_equal_and_opposite_feature_ends_group(mirror):
    _, f = components(mirror, near=True)
    groups = {}
    assert [s.mid_bi_idx for s in tx._filter_extreme_sequences([f(2), f(5), f(9), f(14)], groups)] == [2, 5, 14]
    assert not groups
    _, f = components(mirror)
    seq = [f(2), f(5), f(8), f(9), f(14)]
    assert tx._filter_extreme_sequences(seq, groups) == seq and not groups


@pytest.mark.parametrize('bad', ['price', 'kline', 'date', 'direction'])
def test_stale_junction_cannot_authorize_replacing_a_feature(bad):
    bis, f = components()
    groups = {}
    fs = tx._filter_extreme_sequences([f(2), f(5), f(9), f(14)], groups)
    rows = [xd.XianDuan.from_tzxl(f(a), f(b), bis) for a, b in [(2, 9), (9, 14)]]
    if bad == 'price':
        rows[0].end_price = rows[1].start_price = rows[1].start_price + .01
    elif bad == 'kline':
        rows[0].end_idx = rows[1].start_idx = rows[1].start_idx + 1
    elif bad == 'date':
        rows[0].end_time = rows[1].start_time = rows[1].start_time + pd.Timedelta(days=1)
    else:
        rows[0].xianduan_type, rows[1].xianduan_type = rows[1].xianduan_type, rows[0].xianduan_type
    result, selected = resolve_equal_extreme_seams(rows, fs, bis, groups)
    assert result is rows and selected is fs


def test_no_new_seam_in_an_unrelated_coarse_segment():
    bis, f = components()
    groups = {}
    fs = tx._filter_extreme_sequences([f(2), f(5), f(9), f(14)], groups)
    rows = [xd._make_fake_last(bis, 2, 13, bis[2].is_up())]
    result, selected = resolve_equal_extreme_seams(rows, fs, bis, groups)
    assert result is rows and selected is fs
