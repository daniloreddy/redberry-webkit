"""The errors of the notify package, kept apart so the framework can re-export them without the `notify` extra."""

from __future__ import annotations


class NotifyError(Exception):
    """Failure of the notify package; messages never carry a URL or a secret."""


class NoChannelsError(NotifyError):
    """No channel is complete: nothing is configured."""
