"""Regression: provisional endpoint repairs must not escape as internal fake segments."""

import pytest

from CLPainter.web.backend.app.toolbox import datacube as dc
from CLPainter.web.backend.app.toolbox import xianduan as xd


def test_internal_endpoint_repair_without_reference(monkeypatch, require_raw_data):
    source = require_raw_data / 'freq=1day/market=cn/asset_class=fund/510230SH.pkl'
    cache = dc._DataCache(source)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    cache.ensure_loaded()
    segments = cache.xian_duan_list
    assert all(not isinstance(s, xd.FakeXianDuanLast) for s in segments[:-1])
    assert all(not isinstance(s, xd.FakeXianDuanFirst) for s in segments[1:])
    # Keep both sides of the historical repair; never hide it by truncating the chart.
    rows = [(s.start_bi_idx, s.end_bi_idx) for s in segments]
    assert (219, 225) in rows and (259, 267) in rows
    crossing = [s for s in segments if s.start_bi_idx <= 253 and s.end_bi_idx >= 237]
    assert crossing
    for s in crossing:
        assert isinstance(s, xd.XianDuan)
        real = xd.XianDuan.from_tzxl(s.left_tzxl, s.right_tzxl, cache.bi_list)
        assert real.is_finished and (real.start_bi_idx, real.end_bi_idx) == (s.start_bi_idx, s.end_bi_idx)
        covered = cache.bi_list[s.start_bi_idx:s.end_bi_idx + 1]
        assert {s.start_price, s.end_price} == {min(b.low_price for b in covered), max(b.high_price for b in covered)}

    rebuilt = dc._DataCache(source, reference_xian_duan_list=segments)
    rebuilt.ensure_loaded()
    assert [(type(s), s.start_bi_idx, s.end_bi_idx) for s in rebuilt.xian_duan_list] == [
        (type(s), s.start_bi_idx, s.end_bi_idx) for s in segments
    ]


@pytest.mark.parametrize(('types', 'errors'), [
    ([], []), ([xd.FakeXianDuanFirst], [None]), ([xd.FakeXianDuanLast], [None]),
    ([xd.FakeXianDuanFirst, xd.FakeXianDuanLast], [None, None]),
    ([xd.FakeXianDuanLast, xd.FakeXianDuanFirst], ['fake_last_not_terminal', 'fake_first_not_initial']),
    ([xd.FakeXianDuanFirst] * 2, [None, 'fake_first_not_initial']),
    ([xd.FakeXianDuanLast] * 2, ['fake_last_not_terminal', None]),
])
def test_boundary_roles_use_list_position_not_stored_index(types, errors):
    from CLPainter.web.backend.app.toolbox.segment_roles import role_error
    assert [role_error(cls(), i, len(types)) for i, cls in enumerate(types)] == errors


@pytest.mark.parametrize(('symbol', 'asset', 'freq', 'expected'), [
    ('159870SZ', 'fund', '1week', [xd.FakeXianDuanFirst, xd.FakeXianDuanLast]),
    ('159307SZ', 'fund', '1day', [xd.XianDuan]),
])
def test_no_first_unless_its_right_boundary_can_be_confirmed(
    monkeypatch, require_raw_data, require_curated_data, symbol, asset, freq, expected,
):
    path = f'freq={freq}/market=cn/asset_class={asset}/{symbol}.pkl'
    old = dc._load_pickle_compatible(require_curated_data / path)
    cache = dc._DataCache(require_raw_data / path, reference_xian_duan_list=old.xian_duan_list)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    cache.ensure_loaded()
    assert [type(s) for s in cache.xian_duan_list] == expected


def test_cannot_invent_a_parent_for_an_unconfirmed_split(monkeypatch, require_raw_data):
    from CLPainter.web.backend.app.toolbox.segment_roles import finalize_segment_roles
    p = require_raw_data / 'freq=1day/market=cn/asset_class=stock/002239SZ.pkl'
    cache = dc._DataCache(p)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', False)
    cache.ensure_loaded()
    with pytest.raises(ValueError, match='No confirmed partition'):
        finalize_segment_roles(cache.xian_duan_list, cache._te_zheng_xu_lie, cache.bi_list)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    new = dc._DataCache(p)
    new.ensure_loaded()
    parent = next(s for s in new.xian_duan_list if (s.start_bi_idx, s.end_bi_idx) == (230, 254))
    assert type(parent) is xd.XianDuan and parent.is_finished
    assert any((s.start_bi_idx, s.end_bi_idx) == (255, 259) for s in new.xian_duan_list)


@pytest.mark.parametrize('symbol', ['002831SZ', '688306SH'])
def test_prefer_a_legal_boundary_over_rollback_to_a_penetrated_parent(monkeypatch, require_raw_data, symbol):
    from CLPainter.web.backend.scripts.validation.check_xianduan_invariants import _check_segment_extremes
    path = require_raw_data / f'freq=30min/market=cn/asset_class=stock/{symbol}.pkl'
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_ADJACENT_SPLIT_RECOVERY', True)
    c = dc._DataCache(path)
    c.ensure_loaded()
    for s in c.xian_duan_list:
        if isinstance(s, xd.XianDuan) and (s.start_bi_idx, s.end_bi_idx) in {(20, 30), (23, 47)}:
            assert not _check_segment_extremes(s, c.bi_list)
    assert len(c.xian_duan_list) >= 4  # retain the established suffix, not an empty chart


def test_rolling_window_rejects_penetrated_parent_and_retains_suffix(replay_source, monkeypatch):
    from CLPainter.web.backend.scripts.validation.check_xianduan_invariants import _check_segment_extremes

    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    cache = dc._DataCache(replay_source('688306SH', '30min', '2026-11-27'))
    xs = cache.xian_duan_list
    assert [(type(s), s.start_bi_idx, s.end_bi_idx) for s in xs] == [
        (xd.FakeXianDuanFirst, 41, 47), (xd.XianDuan, 48, 78),
        (xd.XianDuan, 79, 83), (xd.FakeXianDuanLast, 84, 88),
    ]
    assert (xs[0].start_price, xs[0].end_price) == (8.29, 10.92) and xs[0].is_finished
    assert not any(_check_segment_extremes(s, cache.bi_list) for s in xs)
    xd._validate_xianduan_structure(xs, cache.bi_list)


@pytest.mark.parametrize('cutoff', ['13:30', '14:00', '15:00'])
def test_adjacent_penetrated_splits_on_rolling_window(replay_source, monkeypatch, cutoff):
    path = replay_source('688306SH', '30min', f'2026-12-04 {cutoff}:00', start='2026-02-05 10:00:00')
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    before = [(xd.FakeXianDuanFirst, 35, 41, 8.29, 10.92), (xd.XianDuan, 42, 72, 10.92, 7.52),
              (xd.XianDuan, 73, 77, 7.52, 11.58), (xd.XianDuan, 78, 82, 11.58, 7.54),
              (xd.FakeXianDuanLast, 83, 87, 7.54, 9.58)]
    after = [(xd.XianDuan, 73, 77, 7.52, 11.58), (xd.XianDuan, 78, 82, 11.58, 7.54),
             (xd.XianDuan, 83, 85, 7.54, 9.63), (xd.FakeXianDuanLast, 86, 90, 9.63, 8.62)]
    for enabled in (False, True):
        monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_ADJACENT_SPLIT_RECOVERY', enabled)
        cache = dc._DataCache(path)
        if cutoff != '13:30' and not enabled:
            with pytest.raises(ValueError, match='No confirmed partition around internal segment 2026-04-07'):
                cache.ensure_loaded()
            continue
        segments = cache.xian_duan_list
        assert [(type(s), s.start_bi_idx, s.end_bi_idx, s.start_price, s.end_price) for s in segments] == (
            before if cutoff == '13:30' else after
        )
        xd._validate_xianduan_structure(segments, cache.bi_list)
        if cutoff != '13:30':
            assert all(s.is_finished for s in segments[:-1])


@pytest.mark.parametrize('missing_parent', [(17, 41), (42, 82)])
def test_adjacent_recovery_requires_both_original_splits(replay_source, monkeypatch, missing_parent):
    path = replay_source('688306SH', '30min', '2026-12-04 14:00:00', start='2026-02-05 10:00:00')
    finalize = dc.finalize_segment_roles

    def without_one_parent(segments, features, bis, parents, **kwargs):
        assert missing_parent in parents
        return finalize(segments, features, bis, {k: v for k, v in parents.items() if k != missing_parent}, **kwargs)

    monkeypatch.setattr(dc, 'finalize_segment_roles', without_one_parent)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_ADJACENT_SPLIT_RECOVERY', True)
    with pytest.raises(ValueError, match='No confirmed partition'):
        dc._DataCache(path).ensure_loaded()
