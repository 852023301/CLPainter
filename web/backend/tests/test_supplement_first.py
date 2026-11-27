"""Candidate prefix completion, using actual raw data, never a symbol-specific production rule."""
from copy import copy

import pytest

from CLPainter.web.backend.app.toolbox import datacube as dc, xianduan as xd


@pytest.mark.parametrize('code,freq,start,stop,up', [
    ('688755SH', '1day', 1, 6, True), ('003041SZ', '1week', 0, 7, False),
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
