from __future__ import annotations

import asyncio
import logging
import smtplib
import socket
import socketserver
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from redberry_webkit import notify
from redberry_webkit.logging_utils import CredentialFilter
from redberry_webkit.notify import (
    KEY_SMTP_FROM,
    KEY_SMTP_HOST,
    KEY_SMTP_PASSWORD,
    KEY_SMTP_PORT,
    KEY_SMTP_TO,
    KEY_SMTP_USER,
    KEY_TELEGRAM_BOT_TOKEN,
    KEY_TELEGRAM_CHAT_ID,
    Dispatcher,
    NoChannelsError,
    NotifyError,
)

TOKEN = "123456:TOPSECRET-token"
PASSWORD = "pw-secret-9"
TELEGRAM_KEYS = {KEY_TELEGRAM_BOT_TOKEN: TOKEN, KEY_TELEGRAM_CHAT_ID: "42"}


def config(values: dict[str, str]) -> Callable[[str, str], str]:
    return lambda key, default: values.get(key, default)


def assert_no_token(text: str) -> None:
    assert "TOPSECRET" not in text
    assert "123456:" not in text


def notify_log(caplog: pytest.LogCaptureFixture) -> str:
    # httpx logs the raw URL (token included) at INFO; the app's handlers scrub it, caplog does not.
    return "\n".join(record.getMessage() for record in caplog.records if record.name.startswith("redberry_webkit"))


def closed_url() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}"


@dataclass
class Reply:
    status: int = 200
    body: str = "{}"
    delay: float = 0.0
    location: str | None = None
    hits: list[tuple[str, dict[str, list[str]]]] = field(default_factory=list)


@contextmanager
def telegram_server(reply: Reply) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            form = parse_qs(self.rfile.read(length).decode("utf-8"))
            reply.hits.append((self.path, form))
            if reply.delay:
                time.sleep(reply.delay)
            self.send_response(reply.status)
            if reply.location:
                self.send_header("Location", reply.location)
            payload = reply.body.encode("utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "cfg,want",
    [
        ({}, []),
        ({KEY_TELEGRAM_BOT_TOKEN: "x"}, []),
        (TELEGRAM_KEYS, ["telegram"]),
        ({KEY_SMTP_HOST: "h"}, []),
        ({KEY_SMTP_HOST: "h", KEY_SMTP_USER: "u"}, []),
        ({KEY_SMTP_HOST: "h", KEY_SMTP_USER: "u", KEY_SMTP_TO: "a@b.c"}, ["email"]),
        ({KEY_SMTP_HOST: "h", KEY_SMTP_FROM: "f@b.c", KEY_SMTP_TO: "a@b.c, ,"}, ["email"]),
        (
            {
                KEY_TELEGRAM_BOT_TOKEN: "x",
                KEY_TELEGRAM_CHAT_ID: "1",
                KEY_SMTP_HOST: "h",
                KEY_SMTP_USER: "u",
                KEY_SMTP_TO: "a@b.c",
            },
            ["telegram", "email"],
        ),
    ],
)
def test_channels_by_configuration(cfg: dict[str, str], want: list[str]) -> None:
    assert [channel.name for channel in Dispatcher(config(cfg)).channels()] == want


@pytest.mark.parametrize(
    "raw,want",
    [("abc", 587), ("0", 587), ("-5", 587), ("70000", 587), ("465", 465), (" 2525 ", 2525), ("", 587)],
)
def test_invalid_port_is_587(raw: str, want: int) -> None:
    assert Dispatcher(config({KEY_SMTP_PORT: raw}))._smtp_port() == want


async def test_notify_without_channels_raises_no_channels() -> None:
    with pytest.raises(NoChannelsError):
        await Dispatcher(config({})).notify("s", "b")


async def test_telegram_sends_form() -> None:
    reply = Reply()
    with telegram_server(reply) as base:
        await Dispatcher(config(TELEGRAM_KEYS), telegram_base_url=base).notify("Subj", "Body line")
    assert [path for path, _ in reply.hits] == [f"/bot{TOKEN}/sendMessage"]
    form = reply.hits[0][1]
    assert form["chat_id"] == ["42"]
    assert form["text"] == ["Subj\n\nBody line"]


async def test_telegram_error_body_is_cut_and_has_no_token(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    reply = Reply(status=400, body=f"bad {TOKEN} " + "é" * 1000)
    with telegram_server(reply) as base, pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(TELEGRAM_KEYS), telegram_base_url=base).notify("s", "b")
    message = str(excinfo.value)
    prefix = "telegram: http 400: "
    assert message.startswith(prefix)
    assert len(message) - len(prefix) <= 512
    assert_no_token(message)
    assert_no_token(notify_log(caplog))
    assert "notification failed on telegram" in notify_log(caplog)


async def test_telegram_redirect_is_not_followed() -> None:
    reply = Reply(status=302, location="/elsewhere")
    with telegram_server(reply) as base, pytest.raises(NotifyError, match="http 302"):
        await Dispatcher(config(TELEGRAM_KEYS), telegram_base_url=base).notify("s", "b")
    assert [path for path, _ in reply.hits] == [f"/bot{TOKEN}/sendMessage"]


async def test_telegram_transport_error_hides_url() -> None:
    with pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(TELEGRAM_KEYS), telegram_base_url=closed_url()).notify("s", "b")
    assert str(excinfo.value) == "telegram: request failed"


async def test_one_channel_failing_is_not_an_error() -> None:
    reply = Reply()
    cfg = {
        **TELEGRAM_KEYS,
        KEY_SMTP_HOST: "127.0.0.1",
        KEY_SMTP_PORT: "1",
        KEY_SMTP_USER: "u",
        KEY_SMTP_TO: "a@example.com",
    }
    with telegram_server(reply) as base:
        await Dispatcher(config(cfg), telegram_base_url=base).notify("s", "b")
    assert len(reply.hits) == 1


async def test_all_channels_failing_is_an_error(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    cfg = {
        **TELEGRAM_KEYS,
        KEY_SMTP_HOST: "127.0.0.1",
        KEY_SMTP_PORT: "1",
        KEY_SMTP_TO: "a@example.com",
        KEY_SMTP_FROM: "f@example.com",
    }
    with pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(cfg), telegram_base_url=closed_url()).notify("s", "b")
    message = str(excinfo.value)
    assert message.startswith("telegram: request failed; email: ")
    assert "notification failed on telegram" in notify_log(caplog)
    assert "notification failed on email" in notify_log(caplog)
    assert_no_token(message + notify_log(caplog))


async def test_channels_are_sent_in_parallel(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow_deliver(self: object, message: EmailMessage, sender: str, recipients: list[str]) -> None:
        time.sleep(0.5)

    monkeypatch.setattr(notify._EmailChannel, "_deliver", slow_deliver)
    reply = Reply(delay=0.5)
    cfg = {**TELEGRAM_KEYS, KEY_SMTP_HOST: "127.0.0.1", KEY_SMTP_FROM: "f@example.com", KEY_SMTP_TO: "a@example.com"}
    with telegram_server(reply) as base:
        start = time.monotonic()
        await Dispatcher(config(cfg), telegram_base_url=base).notify("s", "b")
        elapsed = time.monotonic() - start
    assert elapsed < 0.9


async def test_deadline_bounds_notify(monkeypatch: pytest.MonkeyPatch) -> None:
    def hanging_deliver(self: object, message: EmailMessage, sender: str, recipients: list[str]) -> None:
        time.sleep(1.0)

    monkeypatch.setattr(notify._EmailChannel, "_deliver", hanging_deliver)
    monkeypatch.setattr(notify, "SEND_TIMEOUT_SECONDS", 0.2)
    cfg = {KEY_SMTP_HOST: "127.0.0.1", KEY_SMTP_FROM: "f@example.com", KEY_SMTP_TO: "a@example.com"}
    start = time.monotonic()
    with pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(cfg)).notify("s", "b")
    assert str(excinfo.value) == "email: timed out"
    assert time.monotonic() - start < 0.9


async def test_cancelled_notify_stays_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    def hanging_deliver(self: object, message: EmailMessage, sender: str, recipients: list[str]) -> None:
        time.sleep(1.0)

    monkeypatch.setattr(notify._EmailChannel, "_deliver", hanging_deliver)
    cfg = {KEY_SMTP_HOST: "127.0.0.1", KEY_SMTP_FROM: "f@example.com", KEY_SMTP_TO: "a@example.com"}
    task = asyncio.create_task(Dispatcher(config(cfg)).notify("s", "b"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class SMTPRecord:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.contexts: list[ssl.SSLContext] = []
        self.message: EmailMessage | None = None
        self.sender = ""
        self.recipients: list[str] = []


def parse_message(raw: bytes) -> EmailMessage:
    return BytesParser(policy=policy.default).parsebytes(raw)


@dataclass
class ScriptedSMTP:
    mail_code: int = 250
    rcpt_codes: dict[str, int] = field(default_factory=dict)
    data_code: int = 250
    envelope_from: str = ""
    envelope_to: list[str] = field(default_factory=list)
    data: list[bytes] = field(default_factory=list)


@contextmanager
def smtp_server(script: ScriptedSMTP) -> Iterator[int]:
    # Plain SMTP speaking the wire protocol; the DATA reader undoes dot-stuffing like a real server.
    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self._reply("220 fake.test ESMTP")
            while True:
                raw = self.rfile.readline()
                if not raw:
                    return
                command = raw.rstrip(b"\r\n").decode("utf-8")
                upper = command.upper()
                if upper.startswith(("EHLO", "HELO")):
                    self._reply("250 fake.test")
                elif upper.startswith("MAIL FROM:"):
                    script.envelope_from = command[10:].strip().strip("<>")
                    self._reply(f"{script.mail_code} server says spam-score 9")
                elif upper.startswith("RCPT TO:"):
                    address = command[8:].strip().strip("<>")
                    script.envelope_to.append(address)
                    self._reply(f"{script.rcpt_codes.get(address, 250)} server says spam-score 9")
                elif upper == "DATA":
                    self._reply("354 end with dot")
                    script.data.append(self._read_data())
                    self._reply(f"{script.data_code} server says spam-score 9")
                elif upper == "QUIT":
                    self._reply("221 bye")
                    return
                else:
                    self._reply("250 ok")

        def _reply(self, line: str) -> None:
            self.wfile.write(line.encode("ascii") + b"\r\n")
            self.wfile.flush()

        def _read_data(self) -> bytes:
            lines: list[bytes] = []
            while True:
                line = self.rfile.readline()
                if not line or line == b".\r\n":
                    return b"".join(lines)
                lines.append(line[1:] if line.startswith(b"..") else line)

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def plain_smtp_config(port: int, **extra: str) -> dict[str, str]:
    return {
        KEY_SMTP_HOST: "127.0.0.1",
        KEY_SMTP_PORT: str(port),
        KEY_SMTP_FROM: "from@example.com",
        KEY_SMTP_TO: "to@example.com",
        **extra,
    }


def install_fake_smtp(monkeypatch: pytest.MonkeyPatch, record: SMTPRecord, *, starttls: bool) -> None:
    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float, context: ssl.SSLContext | None = None) -> None:
            record.calls.append("connect-tls" if context is not None else "connect")
            if context is not None:
                record.contexts.append(context)

        def ehlo(self, name: str = "") -> tuple[int, bytes]:
            record.calls.append("ehlo")
            return 250, b"ok"

        def has_extn(self, name: str) -> bool:
            return starttls and name == "starttls"

        def starttls(self, *, context: ssl.SSLContext) -> tuple[int, bytes]:
            record.calls.append("starttls")
            record.contexts.append(context)
            return 220, b"ready"

        def login(self, user: str, password: str) -> tuple[int, bytes]:
            record.calls.append("login")
            return 235, b"ok"

        def mail(self, sender: str, options: tuple[str, ...] = ()) -> tuple[int, bytes]:
            record.calls.append("mail")
            record.sender = sender
            return 250, b"ok"

        def rcpt(self, recipient: str, options: tuple[str, ...] = ()) -> tuple[int, bytes]:
            record.calls.append("rcpt")
            record.recipients.append(recipient)
            return 250, b"ok"

        def data(self, msg: bytes) -> tuple[int, bytes]:
            record.calls.append("send")
            record.message = parse_message(msg)
            return 250, b"ok"

        def quit(self) -> tuple[int, bytes]:
            record.calls.append("quit")
            return 221, b"bye"

        def close(self) -> None:
            record.calls.append("close")

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)


def email_config(**extra: str) -> dict[str, str]:
    return {
        KEY_SMTP_HOST: "smtp.example.com",
        KEY_SMTP_USER: "user@example.com",
        KEY_SMTP_PASSWORD: PASSWORD,
        KEY_SMTP_TO: "to@example.com",
        **extra,
    }


async def test_email_implicit_tls_on_465_logs_in_and_verifies_certificate(monkeypatch: pytest.MonkeyPatch) -> None:
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=False)
    await Dispatcher(config(email_config(**{KEY_SMTP_PORT: "465"}))).notify("Ciao", "Corpo")
    assert record.calls[0] == "connect-tls"
    assert "login" in record.calls and "send" in record.calls
    assert record.calls.index("login") < record.calls.index("send")
    assert "starttls" not in record.calls
    context = record.contexts[0]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    assert record.message is not None
    assert "Corpo" in str(record.message.get_content())


async def test_email_starttls_with_login(monkeypatch: pytest.MonkeyPatch) -> None:
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=True)
    await Dispatcher(config(email_config())).notify("Ciao", "Corpo")
    assert record.calls[:4] == ["connect", "ehlo", "starttls", "ehlo"]
    assert record.calls.index("login") < record.calls.index("send")
    assert record.contexts[0].verify_mode == ssl.CERT_REQUIRED


async def test_email_login_refused_without_tls(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=False)
    with pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(email_config())).notify("Ciao", "Corpo")
    assert str(excinfo.value) == "email: login refused: server offers no TLS"
    assert "login" not in record.calls and "send" not in record.calls
    assert PASSWORD not in str(excinfo.value) + caplog.text


async def test_email_without_user_accepts_plain_server(monkeypatch: pytest.MonkeyPatch) -> None:
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=False)
    cfg = email_config(**{KEY_SMTP_USER: "", KEY_SMTP_FROM: "from@example.com"})
    await Dispatcher(config(cfg)).notify("Ciao", "Corpo")
    assert "login" not in record.calls
    assert "send" in record.calls


async def test_email_invalid_sender_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=False)
    cfg = email_config(**{KEY_SMTP_FROM: "not an address"})
    with pytest.raises(NotifyError, match="email: invalid address"):
        await Dispatcher(config(cfg)).notify("s", "b")
    assert record.calls == []


async def test_email_crlf_in_recipient_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=False)
    cfg = email_config(**{KEY_SMTP_TO: "to@example.com\r\nBcc: x@example.com"})
    with pytest.raises(NotifyError, match="email: invalid address"):
        await Dispatcher(config(cfg)).notify("s", "b")
    assert "send" not in record.calls


async def test_email_headers_are_built_safely(monkeypatch: pytest.MonkeyPatch) -> None:
    record = SMTPRecord()
    install_fake_smtp(monkeypatch, record, starttls=False)
    cfg = email_config(**{KEY_SMTP_USER: "", KEY_SMTP_FROM: "from@example.com"})
    await Dispatcher(config(cfg)).notify("Perché\r\nBcc: evil@example.com", "riga uno\nriga due è")
    message = record.message
    assert message is not None
    assert message["Bcc"] is None
    subject = str(make_header(decode_header(str(message["Subject"]))))
    assert subject == "Perché  Bcc: evil@example.com"
    assert message["From"] == "from@example.com"
    assert message["Date"]
    assert str(message["Message-ID"]).endswith("@example.com>")
    assert message.get_content_type() == "text/plain"
    assert message.get_content_charset() == "utf-8"
    assert "riga due è" in str(message.get_content())
    assert record.recipients == ["to@example.com"]


async def test_email_display_names_in_header_and_envelope() -> None:
    script = ScriptedSMTP()
    extra = {KEY_SMTP_FROM: "Sender Name <from@example.com>", KEY_SMTP_TO: "Ann Lee <ann@example.com>, bob@example.com"}
    with smtp_server(script) as port:
        await Dispatcher(config(plain_smtp_config(port, **extra))).notify("Ciao", "Corpo")
    assert script.envelope_from == "from@example.com"
    assert script.envelope_to == ["ann@example.com", "bob@example.com"]
    message = parse_message(script.data[0])
    assert str(message["From"]) == "Sender Name <from@example.com>"
    assert str(message["To"]) == "Ann Lee <ann@example.com>, bob@example.com"


async def test_quoted_display_name_is_not_quoted_twice() -> None:
    script = ScriptedSMTP()
    extra = {KEY_SMTP_FROM: "a@b.it", KEY_SMTP_TO: '"Rossi D." <rcpt@example.com>'}
    with smtp_server(script) as port:
        await Dispatcher(config(plain_smtp_config(port, **extra))).notify("Ciao", "Corpo")
    assert script.envelope_to == ["rcpt@example.com"]
    message = parse_message(script.data[0])
    assert str(message["To"]) == '"Rossi D." <rcpt@example.com>'


async def test_one_refused_recipient_fails_the_send_without_data() -> None:
    script = ScriptedSMTP(rcpt_codes={"bob@example.com": 550})
    with smtp_server(script) as port:
        cfg = plain_smtp_config(port, **{KEY_SMTP_TO: "ann@example.com, bob@example.com"})
        with pytest.raises(NotifyError) as excinfo:
            await Dispatcher(config(cfg)).notify("Ciao", "Corpo")
    assert str(excinfo.value) == "email: rcpt to: 550"
    assert "spam-score" not in str(excinfo.value)
    assert script.envelope_to == ["ann@example.com", "bob@example.com"]
    assert script.data == []


async def test_refused_mail_from_fails_the_send() -> None:
    script = ScriptedSMTP(mail_code=553)
    with smtp_server(script) as port, pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(plain_smtp_config(port))).notify("Ciao", "Corpo")
    assert str(excinfo.value) == "email: mail from: 553"
    assert "spam-score" not in str(excinfo.value)
    assert script.envelope_to == []
    assert script.data == []


async def test_refused_message_at_end_of_data_fails_the_send() -> None:
    script = ScriptedSMTP(data_code=554)
    with smtp_server(script) as port, pytest.raises(NotifyError) as excinfo:
        await Dispatcher(config(plain_smtp_config(port))).notify("Ciao", "Corpo")
    assert str(excinfo.value) == "email: data: 554"
    assert "spam-score" not in str(excinfo.value)


async def test_body_with_accents_and_leading_dot_arrives_intact() -> None:
    body = "Perché è pronto\n.punto iniziale\n..due punti\nultima riga"
    script = ScriptedSMTP()
    with smtp_server(script) as port:
        await Dispatcher(config(plain_smtp_config(port))).notify("Ciao", body)
    raw = script.data[0]
    assert raw.isascii()
    message = parse_message(raw)
    assert message.get_content().splitlines() == body.splitlines()


async def test_httpx_info_line_is_redacted_by_credential_filter() -> None:
    class Collect(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.lines: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.lines.append(self.format(record))

    handler = Collect()
    handler.addFilter(CredentialFilter())
    httpx_logger = logging.getLogger("httpx")
    previous_level = httpx_logger.level
    httpx_logger.addHandler(handler)
    httpx_logger.setLevel(logging.INFO)
    try:
        with telegram_server(Reply()) as base:
            await Dispatcher(config(TELEGRAM_KEYS), telegram_base_url=base).notify("s", "b")
    finally:
        httpx_logger.removeHandler(handler)
        httpx_logger.setLevel(previous_level)
    joined = "\n".join(handler.lines)
    assert "sendMessage" in joined
    assert_no_token(joined)
    assert "/bot***/sendMessage" in joined
