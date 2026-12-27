"""Framework-free same-origin check for state-changing requests (same logic as the Java webkit)."""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlsplit

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def is_same_origin(method: str, headers: Mapping[str, str], peer_ip: str, trusted_proxies: set[str]) -> bool:
    """True when the request may proceed: safe methods pass, else Sec-Fetch-Site or Origin must confirm same-origin."""
    if method.upper() in _SAFE_METHODS:
        return True
    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site.strip().lower() == "same-origin"
    origin = headers.get("origin")
    if origin is None:
        return False
    forwarded = headers.get("x-forwarded-host")
    expected = ""
    if forwarded is not None and peer_ip in trusted_proxies:
        expected = forwarded.split(",", 1)[0].strip()
    if not expected:
        expected = (headers.get("host") or "").strip()
    if not expected:
        return False
    try:
        origin_host = urlsplit(origin.strip()).netloc
    except ValueError:
        return False
    if not origin_host:
        return False
    return origin_host.lower() == expected.lower()
