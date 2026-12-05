"""Resolve provisional segment repairs before assigning indices or computing centres."""
from functools import lru_cache

import numpy as np

from .bi import BiBase
from .tezhengxulie import TeZhengXuLie
from .xianduan import (
    FakeXianDuanFirst, FakeXianDuanLast, XianDuan, XianDuanBase, XianDuanContext, XianDuanInvariants,
    _fake_start_index, _make_fake_first, _make_fake_last, _try_promote_fake, _validate_xianduan_structure,
)


def role_error(segment: XianDuanBase, index: int, count: int) -> str | None:
    if isinstance(segment, FakeXianDuanFirst) and index != 0:
        return "fake_first_not_initial"
    if isinstance(segment, FakeXianDuanLast) and index != count - 1:
        return "fake_last_not_terminal"
    return None


def _geometry(segment: XianDuanBase) -> tuple:
    return (segment.start_bi_idx, segment.end_bi_idx, segment.start_idx, segment.end_idx,
            segment.start_time, segment.end_time, segment.start_price, segment.end_price, segment.is_up())


def confirmed_feature_span(
    left: TeZhengXuLie | None, right: TeZhengXuLie | None, bis: list[BiBase], invariants: XianDuanInvariants,
) -> XianDuan | None:
    """Build a real span only from present, opposite, confirmed feature boundaries."""
    if left is None or right is None or left.type == right.type:
        return None
    start, stop = left.mid_bi_idx, right.mid_bi_idx
    if not 0 <= start < stop <= len(bis) or stop - start < 3:
        return None
    s = XianDuan.from_tzxl(left, right, bis)
    covered = bis[start:stop]
    low, high = min(b.low_price for b in covered), max(b.high_price for b in covered)
    a, b = (low, high) if s.is_up() else (high, low)
    if abs(s.start_price - a) > 1e-8 or abs(s.end_price - b) > 1e-8:
        return None
    return s if s.is_finished and not invariants.check([s]) else None


def prepend_missing_first(
    segments: list[XianDuanBase], features: list[TeZhengXuLie], bis: list[BiBase],
) -> list[XianDuanBase]:
    """Try one opposite prefix into the *start* of the first retained segment; never change the suffix."""
    if not segments or not isinstance(segments[0], (XianDuan, FakeXianDuanLast)):
        return segments
    head = segments[0]
    if isinstance(head, FakeXianDuanLast) and len(segments) != 1:
        return segments
    stop, up = head.start_bi_idx, not head.is_up()
    if not 3 <= stop <= head.end_bi_idx < len(bis) or bis[stop].is_up() == up or bis[stop - 1].is_up() != up:
        return segments
    boundary = (head.start_time, head.start_idx, head.start_price)
    start_of_head = bis[stop]
    if boundary != (start_of_head.start_time, start_of_head.start_idx, start_of_head.start_price):
        return segments
    right = next((f for f in features if f.mid_bi_idx == stop and f.is_top() == up), None)
    if (right is None or (right.start_time, right.start_idx, right.start_price) != boundary
            or not 0 <= right.left_bi_idx < stop < right.right_bi_idx <= head.end_bi_idx):
        return segments
    bound = head.left_tzxl
    if bound is not None and (bound.type != right.type or bound.bi_idx_list != right.bi_idx_list):
        return segments
    start = _fake_start_index(bis, stop - 1, up)
    if start is None or bis[start].is_up() != up or any(start <= f.mid_bi_idx < stop for f in features):
        return segments  # No left confirmation to relabel and no confirmed internal turn to swallow.
    if sum(b.is_up() == up and b.start_price == bis[start].start_price for b in bis[:stop]) != 1:
        return segments  # Do not pick an arbitrary one of several equal starting extrema.
    covered = bis[start:stop]
    low, high = min(b.low_price for b in covered), max(b.high_price for b in covered)
    if low >= high or (bis[start].start_price, head.start_price) != ((low, high) if up else (high, low)):
        return segments
    for i in range(start, stop):
        a, b = bis[i], bis[i + 1]
        if (a.start_idx >= a.end_idx or a.start_time >= a.end_time or a.start_price == a.end_price
                or a.is_up() != (a.end_price > a.start_price) or a.is_up() == b.is_up()
                or (a.end_time, a.end_idx, a.end_price) != (b.start_time, b.start_idx, b.start_price)):
            return segments
    if isinstance(head, XianDuan):
        end = next((f for f in features if f.mid_bi_idx == head.end_bi_idx + 1), None)
        if end is None or head.right_tzxl is None or head.right_tzxl.bi_idx_list != end.bi_idx_list:
            return segments
        ctx = XianDuanContext(bis, features, np.array([b.high_price for b in bis]),
                              np.array([b.low_price for b in bis]), {})
        real = confirmed_feature_span(right, end, bis, XianDuanInvariants(ctx))
        if bound is None or real is None or _geometry(real) != _geometry(head):
            return segments
    else:
        last = bis[head.end_bi_idx]
        tail = bis[stop:head.end_bi_idx + 1]
        lo, hi = min(b.low_price for b in tail), max(b.high_price for b in tail)
        if (len(tail) < 3 or lo >= hi or last.is_up() != head.is_up()
                or (last.end_time, last.end_idx, last.end_price) != (head.end_time, head.end_idx, head.end_price)
                or (head.start_price, head.end_price) != ((lo, hi) if head.is_up() else (hi, lo))):
            return segments
    first = _make_fake_first(bis, start, stop - 1, up, right)
    if first is None or not first.is_finished:
        return segments
    first.supplemental = True
    return [first, *segments]


def finalize_segment_roles(
    segments: list[XianDuanBase], features: list[TeZhengXuLie], bis: list[BiBase],
    split_parents: dict[tuple[int, int], XianDuan] | None = None,
    *, recover_adjacent_splits: bool = False,
) -> list[XianDuanBase]:
    """Preserve unrelated ranges. Confirm or re-partition an interior proposal; never omit a middle span."""
    n = len(segments)
    misplaced = [i for i, s in enumerate(segments) if role_error(s, i, n)]
    if not misplaced:
        return segments
    by_pen = {f.mid_bi_idx: f for f in features}
    ctx = XianDuanContext(bis, features, np.array([b.high_price for b in bis]),
                          np.array([b.low_price for b in bis]), {})
    invariants = XianDuanInvariants(ctx)

    @lru_cache(None)
    def confirmed(start, stop):
        return confirmed_feature_span(by_pen.get(start), by_pen.get(stop), bis, invariants)

    def exact(s):
        real = confirmed(s.start_bi_idx, s.end_bi_idx + 1)
        return real if real is not None and _geometry(real) == _geometry(s) else None

    def as_first(s):
        right = by_pen.get(s.end_bi_idx + 1)
        if right is None or right.is_top() != s.is_up() or right.start_time != s.end_time:
            return None
        # A complete but geometrically invalid real cannot bypass checks as a First.
        if _try_promote_fake(s, features, bis) is not None:
            return None
        first = _make_fake_first(bis, s.start_bi_idx, s.end_bi_idx, s.is_up(), right)
        return first if first and first.is_finished and _geometry(first) == _geometry(s) else None

    # A terminal type on a historical range is not evidence of confirmation. In an
    # interior split the shortened head is part of the same repair transaction.
    fixed = list(segments)
    real_indices = [i for i, s in enumerate(segments) if isinstance(s, XianDuan)]
    last_real = real_indices[-1] if real_indices else -1
    for i in misplaced:
        fixed[i] = exact(segments[i])
        if 0 < i < last_real and isinstance(segments[i - 1], XianDuan):
            fixed[i - 1] = exact(segments[i - 1])

    # Discard only unsupported leading proposals, never a confirmed suffix. A
    # trailing run without another real may stop at its first unconfirmed tail.
    lo, hi = 0, n
    # Promotions are real anchors too: do not throw away an already confirmed
    # prefix just because every input object happened to carry the Last label.
    anchors = [i for i in range(n) if isinstance(segments[i], XianDuan) or isinstance(fixed[i], XianDuan)]
    first_real = anchors[0] if anchors else n - 1
    last_real = anchors[-1] if anchors else -1
    for i in reversed(range(first_real)):
        if fixed[i] is None:
            first = as_first(segments[i])
            lo = i + (first is None)
            fixed[i] = first
            break
    for i in range(max(lo, last_real + 1), n):
        if fixed[i] is None and isinstance(segments[i], FakeXianDuanLast):
            fixed[i], hi = segments[i], i + 1
            break

    def boundary_edge(begin, end, first):
        if end - begin < 3:
            return None
        up = bis[begin].is_up()
        if up != bis[end - 1].is_up():
            return None
        covered = bis[begin:end]
        low, high = min(b.low_price for b in covered), max(b.high_price for b in covered)
        if (bis[begin].start_price, bis[end - 1].end_price) != ((low, high) if up else (high, low)):
            return None
        if first:
            right = by_pen.get(end)
            if right is None or right.is_top() != up:
                return None
            s = _make_fake_first(bis, begin, end - 1, up, right)
            return s if s is not None and s.is_finished else None
        left = by_pen.get(begin)
        if left is None or left.is_top() == up:
            return None
        return _make_fake_last(bis, begin, end - 1, up, left, require_enough_bi=True)

    @lru_cache(None)
    def partition(start, stop, allow_first=False, allow_last=False):
        # Reachability over actual feature boundaries, not over arbitrary extrema.
        # Prefer fewer replacement segments; outside this window keep objects as-is.
        routes = {start: []}
        for end in sorted({p for p in by_pen if start < p <= stop} | {stop}):
            for begin in sorted(routes, key=lambda p: len(routes[p])):
                edge = confirmed(begin, end)
                if edge is None and allow_first and begin == start:
                    edge = boundary_edge(begin, end, first=True)
                if edge is None and allow_last and end == stop:
                    edge = boundary_edge(begin, end, first=False)
                if edge is not None:
                    routes[end] = routes[begin] + [edge]
                    break
        return routes.get(stop)

    def current_parent(start: int, end: int, parent: XianDuan) -> XianDuan | None:
        left, right = by_pen.get(start), by_pen.get(end + 1)
        if not isinstance(parent, XianDuan) or left is None or right is None or left.type == right.type:
            return None
        original = XianDuan.from_tzxl(left, right, bis)
        return original if original.is_finished and _geometry(original) == _geometry(parent) else None

    def can_restart_at_confirmed_suffix(i: int, j: int) -> bool:
        """Last resort: a series of penetrated splits has an unjoinable but proven suffix."""
        if not split_parents or j >= hi or not isinstance(fixed[j], XianDuan):
            return False
        anchor = fixed[j].start_bi_idx
        turn = by_pen.get(anchor)
        if turn is None or not anchor:
            return False
        # If the confirming pen breaks even the most extreme possible start, NO
        # incoming First or real can end here. Never trim just because one route failed.
        overshoot = turn.right_bi.end_price
        breaks_all_starts = (overshoot < min(b.low_price for b in bis[:anchor]) if turn.is_top()
                             else overshoot > max(b.high_price for b in bis[:anchor]))
        if not breaks_all_starts:
            return False

        # Follow actual split boundaries, not adjacent None slots or cached labels.
        # The last parent must straddle j, and all its remaining children must
        # reconnect as exact reals to the next real outside the repair.
        pos, count = i, 0
        while pos < j:
            start = segments[pos].start_bi_idx
            parents = [(end, p) for (begin, end), p in split_parents.items() if begin == start]
            if len(parents) != 1 or not isinstance(segments[pos], XianDuan):
                return False
            end, parent = parents[0]
            original = current_parent(start, end, parent)
            if (original is None or segments[pos].end_bi_idx >= end
                    or not any(v.code == "penetrates_start" for v in invariants.check([original]))):
                return False
            pos += 1
            while pos < hi and segments[pos].start_bi_idx <= end:
                if (not isinstance(segments[pos], FakeXianDuanLast)
                        or segments[pos].start_bi_idx != segments[pos - 1].end_bi_idx + 1):
                    return False
                pos += 1
            if pos == hi or segments[pos - 1].end_bi_idx != end or segments[pos].start_bi_idx != end + 1:
                return False
            count += 1
        return count >= 2 and j < pos and all(
            isinstance(s, XianDuan) and exact(s) is not None for s in fixed[j:pos + 1]
        )

    i = lo
    while i < hi:
        if fixed[i] is not None:
            i += 1
            continue
        j = i + 1
        while j < hi and fixed[j] is None:
            j += 1
        # Widen the failed transaction one existing segment at a time. This can
        # bridge a stale head that cannot legally be kept even on rollback.
        replacement = None
        for extra in range(hi - lo - (j - i) + 1):
            for left_extra in range(max(0, extra - (hi - j)), min(extra, i - lo) + 1):
                a, b = i - left_extra, j + extra - left_extra
                left, right = segments[a], segments[b - 1]
                path = partition(left.start_bi_idx, right.end_bi_idx + 1, a == lo, b == hi)
                if (path and path[0].start_time == left.start_time and path[-1].end_time == right.end_time
                        and path[0].is_up() == left.is_up() and path[-1].is_up() == right.is_up()):
                    replacement = path
                    break
            if replacement is not None:
                break
        if replacement is None:
            # A boundary's displayed extreme can move as more pens arrive. Try a
            # genuine leading segment into the intact suffix, or a genuine tail
            # from the intact prefix; never join disconnected real segments.
            options = []
            first_real_start = min((s.start_bi_idx for s in segments[lo:i] if isinstance(s, XianDuan)), default=None)
            for b in range(j, hi):
                end = segments[b].start_bi_idx
                start = _fake_start_index(bis, end - 1, not segments[b].is_up())
                if start is not None and (first_real_start is None or start <= first_real_start):
                    edge = boundary_edge(start, end, first=True)
                    if edge is not None:
                        options.append((b - lo, lo, b, [edge]))
            for a in range(lo, i + 1):
                begin = segments[a].start_bi_idx
                up = bis[begin].is_up()
                ends = [k for k in range(begin + 2, len(bis)) if bis[k].is_up() == up]
                if ends:
                    end = max(ends, key=lambda k: (bis[k].end_price if up else -bis[k].end_price, k)) + 1
                    # Do not hide a valid real suffix behind an earlier extreme.
                    if end < max((s.end_bi_idx + 1 for s in segments[j:hi] if isinstance(s, XianDuan)), default=0):
                        continue
                    edge = boundary_edge(begin, end, first=False)
                    if edge is not None:
                        options.append((hi - a, a, hi, [edge]))
            if options:
                _, a, b, replacement = min(options, key=lambda option: option[0])
        if replacement is None and split_parents:
            # A failed optional split may be rolled back only to its actual input
            # from THIS generation, never to a range guessed from cache labels.
            for (start, end), parent in split_parents.items():
                a = next((k for k in range(lo, i + 1) if segments[k].start_bi_idx == start), None)
                b = next((k + 1 for k in range(j - 1, hi) if segments[k].end_bi_idx == end), None)
                if a is None or b is None:
                    continue
                original = current_parent(start, end, parent)
                if original is None:
                    continue
                if any(v.code == "penetrates_start" for v in invariants.check([original])):
                    # An invalidated parent cannot anchor the prefix. Only rebase
                    # inside that parent, directly into the intact real suffix.
                    if b >= hi or not isinstance(fixed[b], XianDuan):
                        continue
                    stop = end + 1
                    begin = _fake_start_index(bis, end, parent.is_up())
                    if begin is None or begin < start or fixed[b].start_bi_idx != stop:
                        continue
                    first = boundary_edge(begin, stop, first=True)
                    if first is None or first.is_up() == fixed[b].is_up():
                        continue
                    a, replacement = lo, [first]
                else:
                    replacement = [original]
                break
        if replacement is None:
            if recover_adjacent_splits and can_restart_at_confirmed_suffix(i, j):
                lo = i = j  # Keep the entire confirmed suffix; never splice across the gap.
                continue
            raise ValueError(f"No confirmed partition around internal segment {segments[i].start_time}")
        # Work on private lists; do not mutate inherited or fresh segment geometry.
        fixed[a:b] = replacement
        segments = list(segments[:a]) + replacement + list(segments[b:])
        hi += len(replacement) - (b - a)
        i = a + len(replacement)
    result = fixed[lo:hi]
    if any(role_error(s, i, len(result)) for i, s in enumerate(result)):
        raise ValueError("Misplaced fake segment after role confirmation")
    _validate_xianduan_structure(result, bis)
    return result
