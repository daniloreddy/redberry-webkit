"""Sends one message to every configured channel (Telegram, email), rebuilt from the config getter on every call."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import smtplib
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import format_datetime, make_msgid
from typing import Protocol

import httpx

from redberry_webkit.logging_utils import redact

KEY_TELEGRAM_BOT_TOKEN = "NOTIFY_TELEGRAM_BOT_TOKEN"
KEY_TELEGRAM_CHAT_ID = "NOTIFY_TELEGRAM_CHAT_ID"
KEY_SMTP_HOST = "NOTIFY_SMTP_HOST"
KEY_SMTP_PORT = "NOTIFY_SMTP_PORT"
KEY_SMTP_USER = "NOTIFY_SMTP_USER"
KEY_SMTP_PASSWORD = "NOTIFY_SMTP_PASSWORD"
KEY_SMTP_FROM = "NOTIFY_SMTP_FROM"
KEY_SMTP_TO = "NOTIFY_SMTP_TO"

CHANNEL_TELEGRAM = "telegram"
CHANNEL_EMAIL = "email"

SEND_TIMEOUT_SECONDS = 20.0
DEFAULT_SMTP_PORT = 587
IMPLICIT_TLS_PORT = 465
DEFAULT_TELEGRAM_BASE_URL = "https://api.telegram.org"

_MAX_ERROR_BODY = 512
_MAX_READ_BODY = 4096
_ADDRESS = re.compile(r'[^\s@<>,;:"\\]+@[^\s@<>,;:"\\]+')
_NAMED_ADDRESS = re.compile(r"(?P<name>[^<>]*?)\s*<(?P<address>[^<>]*)>")

logger = logging.getLogger(__name__)


class NotifyError(Exception):
    """Failure of the notify package; messages never carry a URL or a secret."""


class NoChannelsError(NotifyError):
    """No channel is complete: nothing is configured."""


class Channel(Protocol):
    """One way to deliver a message."""

    @property
    def name(self) -> str:
        """Channel name used in logs and errors."""

    async def send(self, subject: str, body: str) -> None:
        """Deliver one message; raises on failure."""


class Dispatcher:
    """Fans a message out to every complete channel."""

    def __init__(self, get: Callable[[str, str], str], *, telegram_base_url: str = DEFAULT_TELEGRAM_BASE_URL) -> None:
        """Create the dispatcher; get reads one config key with a default, on every call."""
        self._get = get
        self._telegram_base_url = telegram_base_url

    def channels(self) -> list[Channel]:
        """Return the channels complete right now (Telegram: token and chat id; email: host, recipients, sender)."""
        out: list[Channel] = []
        token = self._value(KEY_TELEGRAM_BOT_TOKEN)
        chat_id = self._value(KEY_TELEGRAM_CHAT_ID)
        if token and chat_id:
            out.append(_TelegramChannel(token, chat_id, self._telegram_base_url))
        host = self._value(KEY_SMTP_HOST)
        recipients = _split_list(self._value(KEY_SMTP_TO))
        user = self._value(KEY_SMTP_USER)
        sender = self._value(KEY_SMTP_FROM) or user
        if host and recipients and sender:
            out.append(
                _EmailChannel(
                    host=host,
                    port=self._smtp_port(),
                    user=user,
                    password=self._get(KEY_SMTP_PASSWORD, ""),
                    sender=sender,
                    recipients=recipients,
                )
            )
        return out

    async def notify(self, subject: str, body: str) -> None:
        """Send to every channel in parallel within 20 s; succeeds when at least one delivered.

        Raises NoChannelsError when nothing is configured, NotifyError with the joined failures when all failed.
        """
        results = await self.send_each(subject, body)
        failures = [f"{name}: {error}" for name, error in results if error is not None]
        if len(failures) == len(results):
            raise NotifyError("; ".join(failures))

    async def send_each(self, subject: str, body: str) -> list[tuple[str, str | None]]:
        """Send to every channel in parallel within 20 s; return `(channel name, error or None)` per channel.

        Raises NoChannelsError when nothing is configured. Errors never carry a URL or a secret.
        """
        channels = self.channels()
        if not channels:
            raise NoChannelsError("no notification channel configured")
        tasks = [asyncio.create_task(channel.send(subject, body)) for channel in channels]
        try:
            done, _ = await asyncio.wait(tasks, timeout=SEND_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            raise
        results: list[tuple[str, str | None]] = []
        for channel, task in zip(channels, tasks, strict=True):
            if task not in done:
                task.cancel()
                results.append((channel.name, "timed out"))
                logger.warning("notification failed on %s: timed out", channel.name)
                continue
            error = _task_error(task)
            if error is None:
                logger.info("notification sent on %s: %s", channel.name, subject)
            else:
                logger.warning("notification failed on %s: %s", channel.name, error)
            results.append((channel.name, error))
        return results

    def _value(self, key: str, default: str = "") -> str:
        return self._get(key, default).strip()

    def _smtp_port(self) -> int:
        try:
            port = int(self._value(KEY_SMTP_PORT, str(DEFAULT_SMTP_PORT)))
        except ValueError:
            return DEFAULT_SMTP_PORT
        return port if 1 <= port <= 65535 else DEFAULT_SMTP_PORT


class _TelegramChannel:
    """Telegram Bot API sendMessage; redirects are not followed."""

    def __init__(self, token: str, chat_id: str, base_url: str) -> None:
        self._token = token
        self._chat_id = chat_id
        self._base_url = base_url

    @property
    def name(self) -> str:
        """Return the channel name."""
        return CHANNEL_TELEGRAM

    async def send(self, subject: str, body: str) -> None:
        """Post the subject, a blank line and the body to the chat; a non-2xx answer raises with its body cut."""
        url = f"{self._base_url}/bot{self._token}/sendMessage"
        form = {"chat_id": self._chat_id, "text": f"{subject}\n\n{body}"}
        try:
            async with (
                httpx.AsyncClient(timeout=SEND_TIMEOUT_SECONDS, follow_redirects=False) as client,
                client.stream("POST", url, data=form) as response,
            ):
                raw = await _read_capped(response)
                status = response.status_code
        except (httpx.HTTPError, httpx.InvalidURL):
            # The exception text carries the URL, which holds the bot token.
            raise NotifyError("request failed") from None
        if not 200 <= status < 300:
            text = redact(raw.decode("utf-8", errors="replace").replace(self._token, "***").strip())
            raise NotifyError(f"http {status}: {text[:_MAX_ERROR_BODY]}")


class _EmailChannel:
    """Plain-text UTF-8 mail over SMTP: implicit TLS on port 465, STARTTLS when offered otherwise."""

    def __init__(self, *, host: str, port: int, user: str, password: str, sender: str, recipients: list[str]) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._sender = sender
        self._recipients = recipients

    @property
    def name(self) -> str:
        """Return the channel name."""
        return CHANNEL_EMAIL

    async def send(self, subject: str, body: str) -> None:
        """Build the message and deliver it in a thread; the SMTP socket has its own timeout."""
        sender_header, sender = _mailbox(self._sender)
        mailboxes = [_mailbox(recipient) for recipient in self._recipients]
        message = EmailMessage()
        message["From"] = sender_header
        message["To"] = ", ".join(header for header, _ in mailboxes)
        message["Subject"] = _one_line(subject)
        message["Date"] = format_datetime(datetime.now(UTC), usegmt=True)
        message["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2])
        message.set_content(body, cte="quoted-printable")
        await asyncio.to_thread(self._deliver, message, sender, [address for _, address in mailboxes])

    def _deliver(self, message: EmailMessage, sender: str, recipients: list[str]) -> None:
        context = ssl.create_default_context()
        secured = self._port == IMPLICIT_TLS_PORT
        smtp: smtplib.SMTP
        if secured:
            smtp = smtplib.SMTP_SSL(self._host, self._port, timeout=SEND_TIMEOUT_SECONDS, context=context)
        else:
            smtp = smtplib.SMTP(self._host, self._port, timeout=SEND_TIMEOUT_SECONDS)
        try:
            smtp.ehlo()
            if not secured and smtp.has_extn("starttls"):
                smtp.starttls(context=context)
                smtp.ehlo()
                secured = True
            if self._user and not secured:
                raise NotifyError("login refused: server offers no TLS")
            if self._user:
                smtp.login(self._user, self._password)
            _expect(smtp.mail(sender), "mail from")
            for recipient in recipients:
                _expect(smtp.rcpt(recipient), "rcpt to")
            # One refused recipient fails the send: nothing is sent to anybody, so DATA is never started.
            try:
                reply = smtp.data(message.as_bytes(policy=SMTP_POLICY))
            except smtplib.SMTPDataError as exc:
                raise NotifyError(f"data: {exc.smtp_code}") from None
            _expect(reply, "data")
            # The server accepted the message at the end of DATA; a failing QUIT does not undo it.
            with contextlib.suppress(smtplib.SMTPException):
                smtp.quit()
        finally:
            smtp.close()


async def _read_capped(response: httpx.Response) -> bytes:
    chunks = bytearray()
    async for chunk in response.aiter_bytes():
        chunks += chunk
        if len(chunks) >= _MAX_READ_BODY:
            break
    return bytes(chunks[:_MAX_READ_BODY])


def _task_error(task: asyncio.Task[None]) -> str | None:
    if task.cancelled():
        return "cancelled"
    exc = task.exception()
    if exc is None:
        return None
    if isinstance(exc, NotifyError):
        return redact(str(exc))
    return type(exc).__name__


def _one_line(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ")


def _mailbox(value: str) -> tuple[str, str]:
    """Return the header form (keeps the display name) and the bare address of `a@b` or `Name <a@b>`."""
    text = _one_line(value).strip()
    named = _NAMED_ADDRESS.fullmatch(text)
    name, address = (named["name"].strip(), named["address"].strip()) if named else ("", text)
    if not _ADDRESS.fullmatch(address):
        raise NotifyError("invalid address")
    name = _unquote(name)
    if not name:
        return address, address
    return str(Address(display_name=name, addr_spec=address)), address


def _unquote(name: str) -> str:
    """Drop one pair of surrounding double quotes and unescape `\\"` and `\\\\` inside them."""
    if len(name) >= 2 and name[0] == name[-1] == '"':
        return re.sub(r'\\(["\\])', r"\1", name[1:-1])
    return name


def _expect(reply: tuple[int, bytes], phase: str) -> None:
    code = reply[0]
    if not 200 <= code < 300:
        raise NotifyError(f"{phase}: {code}")


def _split_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]
