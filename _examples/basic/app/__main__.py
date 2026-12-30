"""Launcher: `python -m app` from the example's folder."""

from redberry_webkit.framework import run

from .main import running

run(running, "app.main:asgi")
