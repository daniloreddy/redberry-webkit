from __future__ import annotations

import pytest

from redberry_webkit.origin_check import is_same_origin

_TRUSTED: set[str] = {"127.0.0.1"}


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_safe_methods_pass_without_headers(method: str) -> None:
    assert is_same_origin(method, {}, "10.0.0.9", _TRUSTED) is True


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_safe_methods_pass_even_with_cross_site_fetch_header(method: str) -> None:
    assert is_same_origin(method, {"sec-fetch-site": "cross-site"}, "10.0.0.9", _TRUSTED) is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("same-origin", True),
        ("cross-site", False),
        ("same-site", False),
        ("none", False),
    ],
)
def test_post_sec_fetch_site_decides(value: str, expected: bool) -> None:
    assert is_same_origin("POST", {"sec-fetch-site": value}, "10.0.0.9", _TRUSTED) is expected


def test_cross_site_refused_even_with_matching_origin() -> None:
    headers = {"sec-fetch-site": "cross-site", "origin": "http://192.168.1.5:8050", "host": "192.168.1.5:8050"}
    assert is_same_origin("POST", headers, "10.0.0.9", _TRUSTED) is False


def test_post_without_sec_fetch_site_or_origin_refused() -> None:
    assert is_same_origin("POST", {}, "10.0.0.9", _TRUSTED) is False


@pytest.mark.parametrize(
    ("origin", "host", "expected"),
    [
        ("http://192.168.1.5:8050", "192.168.1.5:8050", True),
        ("http://192.168.1.5:9000", "192.168.1.5:8050", False),
        ("http://192.168.1.6:8050", "192.168.1.5:8050", False),
        ("http://APP.Example.Com:8050", "app.example.com:8050", True),
    ],
)
def test_origin_must_match_host(origin: str, host: str, expected: bool) -> None:
    assert is_same_origin("POST", {"origin": origin, "host": host}, "10.0.0.9", _TRUSTED) is expected


@pytest.mark.parametrize("origin", ["null", "http://[bad"])
def test_null_or_malformed_origin_refused(origin: str) -> None:
    headers = {"origin": origin, "host": "192.168.1.5:8050"}
    assert is_same_origin("POST", headers, "10.0.0.9", _TRUSTED) is False


@pytest.mark.parametrize(("peer", "expected"), [("127.0.0.1", True), ("10.0.0.9", False)])
def test_x_forwarded_host_believed_only_from_trusted_proxy(peer: str, expected: bool) -> None:
    headers = {
        "x-forwarded-host": "app.example.com",
        "host": "127.0.0.1:8050",
        "origin": "https://app.example.com",
    }
    assert is_same_origin("POST", headers, peer, _TRUSTED) is expected
