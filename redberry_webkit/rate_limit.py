"""Shared parsing of `N/unit` rate limits: a zero amount is refused like an unparseable value."""

from __future__ import annotations

from limits import RateLimitItem, parse


def parse_rate_limit(raw: str) -> RateLimitItem:
    """Parse a limit such as `60/minute`; ValueError when it is unparseable or zero (zero refuses every request)."""
    item = parse(raw)
    if item.amount == 0:
        raise ValueError(f"rate limit must be greater than zero: {raw!r}")
    return item
