"""Candidate prefix completion, using actual raw data, never a symbol-specific production rule."""
from copy import copy

import pytest

from CLPainter.web.backend.app.toolbox import datacube as dc, xianduan as xd


@pytest.mark.parametrize('code,freq,start,stop,up', [
    ('003041SZ', '1week', 0, 7, False),
    ('000615SZ', '1month', 0, 5, False),
])
def test_recover_first_from_pens_not_old_last(code, freq, start, stop, up, require_raw_data,
                                              require_curated_data, monkeypatch):
    source = require_raw_data / f'freq={freq}/market=cn/asset_class=stock/{code}.pkl'
    path = source.relative_to(require_raw_data)
    ref = dc._load_pickle_compatible(require_curated_data / path).reference_xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', False)
    before = dc._DataCache(source, reference_xian_duan_list=ref).xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', True)
    result = dc._DataCache(source, reference_xian_duan_list=ref).xian_duan_list
    def signature(s):
        return (type(s), s.start_idx, s.end_idx, s.start_time, s.end_time, s.start_price, s.end_price, s.is_up())
    assert list(map(signature, result[1:])) == list(map(signature, before))
    assert result[0].supplemental and result[0].is_finished
    assert [s.idx for s in result] == list(range(len(result)))
    assert type(result[0]) is xd.FakeXianDuanFirst
    assert (result[0].start_bi_idx, result[0].end_bi_idx, result[0].is_up()) == (start, stop - 1, up)
    assert result[1].start_bi_idx == stop and result[1].is_up() != up


@pytest.mark.parametrize('code,freq,why', [
    ('000625SZ', '1quarter', 'too_short'), ('159307SZ', '1day', 'fanbao'),
])
def test_unsupported_prefix_stays_absent(code, freq, why, require_raw_data, require_curated_data, monkeypatch):
    asset = 'stock' if code == '000625SZ' else 'fund'
    path = f'freq={freq}/market=cn/asset_class={asset}/{code}.pkl'
    ref = dc._load_pickle_compatible(require_curated_data / path).reference_xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', True)
    c = dc._DataCache(require_raw_data / path, reference_xian_duan_list=ref)
    segs = c.xian_duan_list
    assert type(segs[0]) is xd.XianDuan
    head = segs[0]
    start = xd._fake_start_index(c.bi_list, head.start_bi_idx - 1, not head.is_up())
    if why == 'too_short':
        assert head.start_bi_idx == 5 and start is None
        assert c.bi_list[4].start_price == 24.58 and c.bi_list[4].end_price == 3.34
    else:
        candidate = xd._make_fake_first(c.bi_list, start, head.start_bi_idx - 1, not head.is_up(), head.left_tzxl)
        assert candidate.is_fanbao()


@pytest.fixture
def weekly(require_raw_data, monkeypatch):
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', False)
    return dc._DataCache(require_raw_data / 'freq=1week/market=cn/asset_class=stock/003041SZ.pkl')


@pytest.mark.parametrize('bad', ['already_first', 'wrong_side', 'date', 'index', 'price', 'missing_pivot',
                                 'inside_pivot', 'opposite_pen', 'pen_gap', 'ambiguous_extreme'])
def test_incomplete_or_ambiguous_evidence_is_noop(weekly, bad):
    from CLPainter.web.backend.app.toolbox.segment_roles import prepend_missing_first
    c = weekly
    segs = [copy(s) for s in c.xian_duan_list]
    head = segs[0]
    bis, features = [copy(b) for b in c.bi_list], list(c._te_zheng_xu_lie)
    if bad == 'already_first':
        segs = prepend_missing_first(segs, features, bis)
        assert segs[0].supplemental
    elif bad == 'wrong_side':
        head.start_bi_idx, head.start_idx, head.start_time, head.start_price = (
            head.end_bi_idx + 1, head.end_idx, head.end_time, head.end_price)
    elif bad == 'date':
        head.start_time = bis[head.start_bi_idx - 1].start_time
    elif bad == 'index':
        head.start_idx += 1
    elif bad == 'price':
        head.start_price += .01
    elif bad == 'missing_pivot':
        features.remove(head.left_tzxl)
    elif bad == 'inside_pivot':
        f = copy(features[0]); f.bi_idx_list = [0, 2, 4]; features.append(f)
    elif bad == 'opposite_pen':
        bis[head.start_bi_idx - 1].bi_type = bis[head.start_bi_idx].bi_type
    elif bad == 'pen_gap':
        bis[1].end_idx -= 1
    else:
        bis[1].end_price = bis[2].start_price = bis[0].start_price
    assert prepend_missing_first(segs, features, bis) is segs


def test_derived_prefix_is_not_inherited_on_rebuild_or_rollback(weekly, monkeypatch):
    source = weekly.special_path
    base = weekly.xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', True)
    on = dc._DataCache(source, reference_xian_duan_list=base).xian_duan_list
    replay = dc._DataCache(source, reference_xian_duan_list=on).xian_duan_list
    key = lambda s: (type(s), s.start_bi_idx, s.end_bi_idx, getattr(s, 'supplemental', False))
    assert on[0].supplemental and list(map(key, on)) == list(map(key, replay))
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', False)
    off = dc._DataCache(source, reference_xian_duan_list=on).xian_duan_list
    assert list(map(key, off)) == list(map(key, base))


def test_prefix_default_and_explicit_opt_out(monkeypatch):
    from CLPainter.web.backend.app._config.settings import Settings

    monkeypatch.delenv('ENABLE_XIANDUAN_PREFIX_FIRST', raising=False)
    assert Settings(_env_file=None).ENABLE_XIANDUAN_PREFIX_FIRST is True
    monkeypatch.setenv('ENABLE_XIANDUAN_PREFIX_FIRST', '0')
    assert Settings(_env_file=None).ENABLE_XIANDUAN_PREFIX_FIRST is False


@pytest.mark.parametrize('as_of,added', [('2026-11-25', True), ('2026-11-27', False)])
def test_daily_prefix_depends_on_unused_pens(replay_source, monkeypatch, as_of, added):
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    old = dc._DataCache(replay_source('688755SH', '1day', '2026-11-25'))
    fs = {f.mid_bi_idx: f for f in old.te_zheng_xu_lie_list}
    # Minimal original reference: the mislabeled leading Last and the first real anchor.
    reference = [xd._make_fake_last(old.bi_list, 0, 5, True), xd.XianDuan.from_tzxl(fs[6], fs[23], old.bi_list)]
    raw = replay_source('688755SH', '1day', as_of)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', False)
    before = dc._DataCache(raw, reference_xian_duan_list=reference).xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', True)
    result = dc._DataCache(raw, reference_xian_duan_list=reference).xian_duan_list

    def signature(s):
        return (type(s), s.start_bi_idx, s.end_bi_idx, s.start_time, s.end_time, s.start_price, s.end_price, s.is_up())

    if added:
        first = result[0]
        assert type(first) is xd.FakeXianDuanFirst and first.supplemental and first.is_finished and first.is_up()
        assert (first.start_bi_idx, first.end_bi_idx, first.start_price, first.end_price) == (1, 5, 43.49, 54.96)
        assert result[1].start_bi_idx == 6 and not result[1].is_up()
        assert list(map(signature, result[1:])) == list(map(signature, before))
    else:
        tail, = result
        assert type(tail) is xd.FakeXianDuanLast and not tail.is_up()
        assert (tail.start_bi_idx, tail.end_bi_idx, tail.end_price) == (0, 28, 21.85)
        assert list(map(signature, result)) == list(map(signature, before))


def test_live_daily_prefix_never_drops_the_suffix(require_raw_data, require_curated_data, monkeypatch):
    from CLPainter.web.backend.scripts.validation.snapshot_structures import canonical_xianduan

    path = 'freq=1day/market=cn/asset_class=stock/688755SH.pkl'
    reference = dc._load_pickle_compatible(require_curated_data / path).reference_xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_STRICT_FAKE_ROLES', True)
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', False)
    before = dc._DataCache(require_raw_data / path, reference_xian_duan_list=reference).xian_duan_list
    monkeypatch.setattr(dc.settings, 'ENABLE_XIANDUAN_PREFIX_FIRST', True)
    after = dc._DataCache(require_raw_data / path, reference_xian_duan_list=reference).xian_duan_list
    added = len(after) - len(before)
    assert added in (0, 1)
    if added:
        assert type(after[0]) is xd.FakeXianDuanFirst and after[0].supplemental and after[0].is_finished
    assert list(map(canonical_xianduan, after[added:])) == list(map(canonical_xianduan, before))
