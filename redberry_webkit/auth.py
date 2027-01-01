from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import itertools
import json
import logging
import os
import secrets
import stat
import threading
import time
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import jwt

logger = logging.getLogger(__name__)

# OWASP 2023 minimum for interactive login (2^17). Existing installs keep whatever N
# they were hashed with — see set_password()/verify_password(), which persist the KDF
# params used at hash time instead of assuming the current module constant, so bumping
# this value never invalidates passwords set under an older version.
_SCRYPT_N = 131072
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

# Params used by every hash written before scrypt_n/r/p started being persisted
# (module versions <=0.1.4, N=16384). A hash with no stored params must be verified
# against these, not the current _SCRYPT_N above, or every pre-existing password breaks.
_LEGACY_SCRYPT_N = 16384
_LEGACY_SCRYPT_R = 8
_LEGACY_SCRYPT_P = 1

# hashlib.scrypt's OpenSSL backend defaults maxmem to 32MB, well under what N=131072,
# r=8 needs (128*N*r*p bytes ≈ 128MB) — without raising it, hashing raises ValueError:
# "memory limit exceeded". Sized generously above the largest params this module uses.
_SCRYPT_MAXMEM = 256 * 1024 * 1024

_FAILED_ATTEMPTS_LIMIT = 5
_FAILED_ATTEMPTS_WINDOW_S = 300
_IP_BLOCK_DURATION_S = 300
_GLOBAL_ATTEMPTS_LIMIT = 20
_GLOBAL_ATTEMPTS_WINDOW_S = 60


class AuthFileError(RuntimeError):
    """auth.json exists but cannot be used; the message names the file and what to do, never its content."""


class AuthManager:
    """Cookie/JWT dashboard auth: scrypt password hashing, JWT sessions, per-IP + global rate limiting."""

    def __init__(self, *, auth_file: Path, cookie_name: str, token_ttl: int) -> None:
        self.auth_file = auth_file
        self.cookie_name = cookie_name
        self.token_ttl = token_ttl
        self._save_lock = threading.Lock()
        self._tmp_counter = itertools.count()
        self._data: dict[str, Any] = self._load_or_init()
        self._failed_attempts: dict[str, list[float]] = {}
        self._blocked_until: dict[str, float] = {}
        self._global_attempts: deque[float] = deque()

    def _load_or_init(self) -> dict[str, Any]:
        # One message for every way the file can't be used (undecodable, unparsable, or a
        # JSON document that isn't an object): the file must stay exactly as it is.
        invalid = f"auth file {self.auth_file} is not valid JSON: restore a backup, or delete it and run set-password"
        try:
            raw = self.auth_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            data: dict[str, Any] = {
                "password_hash": None,
                "salt": None,
                "secret": secrets.token_hex(32),
            }
            self._save_generated(data)
            logger.warning('no password configured yet; run "python -m app set-password" before logging in')
            return data
        except UnicodeDecodeError:
            # read_text() decodes here, so invalid UTF-8 surfaces before json.loads().
            raise AuthFileError(invalid) from None
        except OSError as exc:
            raise AuthFileError(f"auth file {self.auth_file} is not readable ({type(exc).__name__})") from None
        try:
            loaded = json.loads(raw)
        except ValueError:
            # json.JSONDecodeError is a ValueError subclass: a file that can't be parsed
            # gets the same actionable error as an undecodable one.
            raise AuthFileError(invalid) from None
        if not isinstance(loaded, dict):
            # A JSON document that parses but isn't an object (list, number, ...) can't
            # be used either; same message, file left untouched.
            raise AuthFileError(invalid) from None
        loaded.pop("ui_storage_secret", None)
        secret = loaded.get("secret")
        if not isinstance(secret, str) or not secret:
            loaded["secret"] = secrets.token_hex(32)
            self._save_generated(loaded)
        if not loaded.get("password_hash"):
            logger.warning('no password configured yet; run "python -m app set-password" before logging in')
        return loaded

    def _save_generated(self, data: dict[str, Any]) -> None:
        try:
            self._save(data)
        except OSError:
            logger.warning(
                "auth file %s not saved, sessions will end at the next restart", self.auth_file, exc_info=True
            )

    def _save(self, data: dict[str, Any]) -> None:
        # Write to a sibling temp file then atomically rename over the target — a crash
        # mid-write can never leave auth.json truncated/unparsable. The secret (used to
        # sign every session JWT) lives in this file, so a corrupted read would silently
        # invalidate all active sessions. The temp file uses a per-call unique suffix
        # (pid + monotonic counter) rather than a static ".tmp" name, so two concurrent
        # _save calls can never clobber each other's temp file before the rename.
        self.auth_file.parent.mkdir(parents=True, exist_ok=True)
        with self._save_lock:
            tmp_path = self.auth_file.with_suffix(f".{os.getpid()}.{next(self._tmp_counter)}.tmp")
            tmp_path.write_text(json.dumps(data), encoding="utf-8")
            # chmod the temp file BEFORE the rename, not the final path after — os.replace()
            # preserves the source file's mode on POSIX, so auth_file never passes through
            # an umask-determined mode (often world/group-readable) between the rename and
            # a later chmod call. Best-effort: unsupported on Windows (no-op there either
            # way), and a symlink-following chmod on a just-created temp file has no
            # meaningful race to defend against (nothing else can be pointed at this path
            # yet, it was just created with a unique per-call name).
            with contextlib.suppress(OSError):  # best-effort — e.g. unsupported on this filesystem/OS (Windows)
                os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)  # owner read/write only
            os.replace(tmp_path, self.auth_file)

    def has_password(self) -> bool:
        """True if a password has been configured via set_password()."""
        return bool(self._data.get("password_hash"))

    def set_password(self, password: str) -> None:
        """Hash and persist password, overwriting any previous credential.

        Also rotates the JWT signing secret, which invalidates every session token
        issued so far — including one held by an attacker who stole a session cookie.
        Without this, changing the password after a suspected compromise would leave
        any already-issued token (legitimate or stolen) valid until its own expiry,
        defeating the point of the password change. The one side effect: the browser
        that just changed the password also needs to log in again.
        """
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=_SCRYPT_DKLEN,
            maxmem=_SCRYPT_MAXMEM,
        )
        # Build the new state in a copy and only publish it once _save() succeeded: a
        # failed save must never leave an in-memory password the file doesn't have.
        data = dict(self._data)
        data["salt"] = salt.hex()
        data["password_hash"] = digest.hex()
        # Persist the KDF params used at hash time, not just the hash — lets a future
        # bump of the module-level _SCRYPT_N constant tighten cost for new passwords
        # without invalidating (or silently under-verifying) hashes set under an older N.
        data["scrypt_n"] = _SCRYPT_N
        data["scrypt_r"] = _SCRYPT_R
        data["scrypt_p"] = _SCRYPT_P
        data["secret"] = secrets.token_hex(32)
        self._save(data)
        self._data = data

    def verify_password(self, password: str) -> bool:
        """Constant-time check of password against the stored hash."""
        salt_hex = self._data.get("salt")
        hash_hex = self._data.get("password_hash")
        if not salt_hex or not hash_hex:
            return False
        salt = bytes.fromhex(salt_hex)
        n = self._data.get("scrypt_n", _LEGACY_SCRYPT_N)
        r = self._data.get("scrypt_r", _LEGACY_SCRYPT_R)
        p = self._data.get("scrypt_p", _LEGACY_SCRYPT_P)
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=_SCRYPT_DKLEN, maxmem=_SCRYPT_MAXMEM
        )
        return hmac.compare_digest(digest, bytes.fromhex(hash_hex))

    def create_token(self) -> str:
        """Issue a JWT session token valid for token_ttl seconds."""
        payload = {"exp": int(time.time()) + self.token_ttl}
        return jwt.encode(payload, self._data["secret"], algorithm="HS256", headers={"typ": "JWT"})

    def verify_token(self, token: str) -> bool:
        """True if token is a valid, unexpired session JWT."""
        if not token:
            return False
        try:
            jwt.decode(token, self._data["secret"], algorithms=["HS256"])
        except jwt.PyJWTError:
            return False
        return True

    def is_ip_blocked(self, ip: str) -> bool:
        """True if ip is currently locked out from repeated failed login attempts."""
        blocked_until = self._blocked_until.get(ip)
        return blocked_until is not None and blocked_until > time.time()

    def is_global_limited(self) -> bool:
        """True if the global login-attempt rate limit has been hit in the current window."""
        now = time.time()
        while self._global_attempts and self._global_attempts[0] < now - _GLOBAL_ATTEMPTS_WINDOW_S:
            self._global_attempts.popleft()
        return len(self._global_attempts) >= _GLOBAL_ATTEMPTS_LIMIT

    def record_attempt(self, ip: str, *, success: bool) -> None:
        """Record a login attempt for ip; blocks the ip after _FAILED_ATTEMPTS_LIMIT failures."""
        now = time.time()
        self._global_attempts.append(now)
        if success:
            self._failed_attempts.pop(ip, None)
            self._blocked_until.pop(ip, None)
            return
        attempts = self._failed_attempts.setdefault(ip, [])
        attempts.append(now)
        attempts[:] = [t for t in attempts if t > now - _FAILED_ATTEMPTS_WINDOW_S]
        if len(attempts) >= _FAILED_ATTEMPTS_LIMIT:
            self._blocked_until[ip] = now + _IP_BLOCK_DURATION_S

    def purge_expired_blocks(self) -> None:
        """Drop IP blocks and failed-attempt history past expiry — call periodically."""
        now = time.time()
        expired_blocks = [ip for ip, until in self._blocked_until.items() if until <= now]
        for ip in expired_blocks:
            del self._blocked_until[ip]
            self._failed_attempts.pop(ip, None)

        # IPs with 1..(_FAILED_ATTEMPTS_LIMIT - 1) failures never reach _blocked_until, so
        # the sweep above never touches them — without this, _failed_attempts grows
        # unbounded, one entry per distinct (attacker-controlled) IP that ever failed a
        # login at least once, however long ago. Trim each remaining IP's attempt list to
        # the active window and drop any IP left with none.
        stale_ips = []
        for ip, attempts in self._failed_attempts.items():
            attempts[:] = [t for t in attempts if t > now - _FAILED_ATTEMPTS_WINDOW_S]
            if not attempts:
                stale_ips.append(ip)
        for ip in stale_ips:
            del self._failed_attempts[ip]


def verify_api_token(authorization_header: str, valid_tokens: set[str]) -> bool:
    """True if the Authorization header carries a valid Bearer token from valid_tokens."""
    if not authorization_header.startswith("Bearer "):
        return False
    presented = authorization_header.removeprefix("Bearer ").strip()
    try:
        # Compare against every token rather than short-circuiting on the first match —
        # any()'s early exit leaks which position in valid_tokens matched via timing,
        # in principle allowing a binary search of a large token set.
        return sum(hmac.compare_digest(presented, token) for token in valid_tokens) > 0
    except TypeError:
        # compare_digest rejects str operands containing non-ASCII characters outright —
        # a non-ASCII presented token can never legitimately match an ASCII secret, so
        # treat it as "no match" (False) instead of letting the TypeError surface as a 500.
        return False


def is_secure_context(
    headers: Mapping[str, str], client_host: str, trusted_proxies: set[str], connection_secure: bool
) -> bool:
    """True if the request arrived over HTTPS; X-Forwarded-Proto counts only from a trusted proxy."""
    if client_host in trusted_proxies:
        proto = headers.get("x-forwarded-proto", "")
        if proto:
            return proto == "https"
    return connection_secure


def client_ip(headers: Mapping[str, str], client_host: str, trusted_proxies: set[str]) -> str:
    """Resolve the real client IP, trusting forwarded headers only from trusted_proxies.

    X-Forwarded-For's leftmost entry is taken as the client IP. This is only trustworthy
    if the proxy in `trusted_proxies` OVERWRITES the header with the real client address
    (e.g. nginx `proxy_set_header X-Forwarded-For $remote_addr;`) rather than APPENDING to
    whatever the client sent (nginx's own default via `$proxy_add_x_forwarded_for`, which
    lets a client set an arbitrary leftmost IP that survives to this function unchanged).
    An appending proxy defeats per-IP brute-force blocking entirely — an attacker rotates
    a fake X-Forwarded-For value and is never blocked. `CF-Connecting-IP` (checked first)
    doesn't have this problem: Cloudflare sets it itself at the edge, ignoring client input.
    """
    if client_host in trusted_proxies:
        cf = headers.get("cf-connecting-ip", "")
        if cf:
            return cf
        fwd = headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return client_host or "unknown"


async def purge_loop(auth: AuthManager, interval_s: int = 600) -> None:
    """Background loop: purge expired IP blocks from auth every interval_s seconds."""
    while True:
        await asyncio.sleep(interval_s)
        auth.purge_expired_blocks()
