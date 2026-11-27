"""Late selection of equal extreme features for an actual two-segment junction."""
from copy import copy

import numpy as np

from .bi import BiBase
from .segment_roles import _geometry, confirmed_feature_span
from .tezhengxulie import EqualExtremeGroups, TeZhengXuLie
from .xianduan import XianDuan, XianDuanBase, XianDuanContext, XianDuanInvariants


def resolve_equal_extreme_seams(
    segments: list[XianDuanBase], features: list[TeZhengXuLie], bis: list[BiBase],
    groups: EqualExtremeGroups, reference: list[XianDuanBase] | None = None,
) -> tuple[list[XianDuanBase], list[TeZhengXuLie]]:
    """Keep outer anchors fixed. Do not manufacture a split in an unrelated span."""
    if not groups or len(segments) < 2:
        return segments, features
    group_for = {f.mid_bi_idx: key for key, tied in groups.items() for f in tied}
    seams = [i for i in range(len(segments) - 1) if segments[i + 1].start_bi_idx in group_for]
    if not seams:
        return segments, features
    by_pen = {f.mid_bi_idx: f for f in features}
    positions = {f.mid_bi_idx: i for i, f in enumerate(features)}
    invariants = XianDuanInvariants(XianDuanContext(bis, features, np.array([b.high_price for b in bis]),
                                                    np.array([b.low_price for b in bis]), {}))
    reference_pairs = {(_geometry(a), _geometry(b)) for a, b in zip(reference or [], (reference or [])[1:])
                       if isinstance(a, XianDuan) and isinstance(b, XianDuan)}
    resolved, selected = segments, features
    for i in seams:
        a, b = resolved[i:i + 2]
        seam = b.start_bi_idx
        key = group_for[seam]
        tied = groups[key]
        pivot = next(f for f in tied if f.mid_bi_idx == seam)
        point = (pivot.start_time, pivot.start_idx, pivot.start_price)
        if (a.end_bi_idx + 1 != seam or a.is_up() != pivot.is_top() or b.is_up() == pivot.is_top()
                or (a.end_time, a.end_idx, a.end_price) != point or (b.start_time, b.start_idx, b.start_price) != point):
            continue
        # A representative cannot be replaced if a different seam still uses it.
        others = {f.mid_bi_idx for f in tied} - {seam}
        if any(s.start_bi_idx in others or s.end_bi_idx + 1 in others for s in resolved):
            continue
        left, right = by_pen.get(a.start_bi_idx), by_pen.get(b.end_bi_idx + 1)
        if left is None or right is None or (left.start_time, left.start_price, left.start_idx) != (
            a.start_time, a.start_price, a.start_idx
        ) or (right.start_time, right.start_price, right.start_idx) != (b.end_time, b.end_price, b.end_idx):
            continue
        viable = {}
        for f in tied:
            if f.is_top() != a.is_up():
                continue
            before = confirmed_feature_span(left, f, bis, invariants)
            if before is not None:
                after = confirmed_feature_span(f, right, bis, invariants)
                if after is not None:
                    viable[f.mid_bi_idx] = (f, before, after)
        # Retain a proved, previously published pair when still legal on current pens.
        previous = [k for k, (_, l, r) in viable.items() if (_geometry(l), _geometry(r)) in reference_pairs]
        choice = previous[0] if len(previous) == 1 else seam if seam in viable else None
        if choice is None and len(viable) == 1:
            choice = next(iter(viable))
        if choice is None or (choice == key == seam):
            continue
        if choice != key and any(
            getattr(getattr(s, attr, None), "mid_bi_idx", None) == key
            for j, s in enumerate(resolved) if j not in (i, i + 1) for attr in ("left_tzxl", "right_tzxl")
        ):
            continue  # An outside segment still binds the original representative.
        f, l, r = viable[choice]
        if resolved is segments:
            resolved, selected = list(segments), list(features)
        if choice != key:
            f = copy(f)
            f.idx = positions[key]
            l.right_tzxl = r.left_tzxl = f
            selected[positions[key]] = f
            del by_pen[key]
            by_pen[choice] = f
        resolved[i:i + 2] = [l, r]
    return resolved, selected
