"""Map UTC dates to block heights, with batched k-ary search over block headers."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .rpc import RpcError

FANOUT = 32  # headers per round: ~5 rounds for 15M blocks
DAY_MS = 86_400_000
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def parse_day(s: str) -> int:
    """'2026-11-24' (or a full ISO time) -> unix milliseconds, UTC."""
    s = s.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    # Python 3.10 reads only 3 or 6 decimals of a second
    iso = re.sub(r"(:\d\d\.)(\d+)", lambda m: m[1] + m[2][:6].ljust(6, "0"), s)
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        raise ValueError(f"not a date: {s!r} (use YYYY-MM-DD)") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def day_range(start: str, end: str) -> tuple[int, int]:
    """Inclusive UTC days -> [first ms, last ms]. A bare date for `end` covers that whole day, a time
    without fractions that whole second: block times have milliseconds, which the output leaves out."""
    lo = parse_day(start)
    hi = parse_day(end)
    if len(end.strip()) == 10:  # YYYY-MM-DD: through the end of that day
        hi += DAY_MS - 1
    elif hi % 1000 == 0 and "." not in end:
        hi += 999
    if hi < lo:
        raise ValueError(f"--to {end} is before --from {start}")
    return lo, hi


def when(ms: int) -> str:
    # not fromtimestamp(): on Windows it refuses years before 1970 and after 3000
    return (EPOCH + timedelta(milliseconds=ms)).strftime("%Y-%m-%d %H:%M:%SZ")


def _times(rpc: Any, heights: list[int]) -> dict[int, int]:
    res = rpc.batch([("getblockheader", [h, True]) for h in heights])
    out = {}
    for h, r in zip(heights, res):
        if isinstance(r, RpcError):
            raise r
        out[h] = int(r["time"])
    return out


def last_block_at(rpc: Any, target: int, tip: int) -> tuple[int, int] | None:
    """(height, time ms) of the last block with time <= target, or None if the target is before genesis."""
    lo, hi = 0, tip  # invariant: time(lo) <= target < time(hi)
    t = _times(rpc, [lo, hi])
    if target < t[lo]:
        return None
    if target >= t[hi]:
        return hi, t[hi]
    while hi - lo > 1:
        step = max(1, (hi - lo) // (FANOUT + 1))
        probes = sorted({min(hi - 1, lo + step * i) for i in range(1, FANOUT + 1)} - {lo})
        t.update(_times(rpc, probes))
        for h in probes:
            if t[h] <= target:
                lo = h
            else:
                hi = h
                break
    return lo, t[lo]


def block_span(rpc: Any, lo_ms: int, hi_ms: int) -> tuple[int, int, int, int, bool] | None:
    """Blocks whose time is in [lo_ms, hi_ms]: (first, first time, last, last time, whether the range reaches past the
    newest block), or None if there are none."""
    tip = int(rpc.call("getblockcount")) - 1
    before = last_block_at(rpc, lo_ms - 1, tip)
    first = 0 if before is None else before[0] + 1
    last = last_block_at(rpc, hi_ms, tip)
    if last is None or first > last[0]:
        return None
    first_time = _times(rpc, [first])[first]
    return first, first_time, last[0], last[1], last[0] == tip and last[1] < hi_ms


def windows(lo_ms: int, hi_ms: int, days: int = 30) -> list[tuple[int, int]]:
    """Split the inclusive range [lo_ms, hi_ms] into disjoint inclusive windows of at most `days` days."""
    out, step, cur = [], days * DAY_MS, lo_ms
    while cur <= hi_ms:
        end = min(cur + step - 1, hi_ms)
        out.append((cur, end))
        cur = end + 1
    return out

