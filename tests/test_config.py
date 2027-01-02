from __future__ import annotations

import logging
import os
import stat
import time
from pathlib import Path
from typing import Any

import pytest

from redberry_webkit.config import ConfigManager, EnvFileError


def test_missing_env_file_falls_back_to_defaults(tmp_path: Path) -> None:
    config = ConfigManager(defaults={"FOO": "default"}, env_path=tmp_path / "missing.env")
    assert config.get("FOO") == "default"


def test_env_file_overrides_defaults(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=from-env\n", encoding="utf-8")
    config = ConfigManager(defaults={"FOO": "default"}, env_path=env_file)
    assert config.get("FOO") == "from-env"


def test_get_bool_and_get_int(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FLAG=true\nCOUNT=42\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    assert config.get_bool("FLAG") is True
    assert config.get_int("COUNT") == 42
    assert config.get_int("MISSING", 7) == 7


def test_get_float(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("RATIO=3.14\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    assert config.get_float("RATIO") == 3.14
    assert config.get_float("MISSING", 1.5) == 1.5


def test_get_float_unparsable_returns_default(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("RATIO=not-a-number\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    assert config.get_float("RATIO", 9.9) == 9.9


def test_get_public_masks_secret_keys(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("API_TOKEN=shh\nPUBLIC_VAL=visible\n", encoding="utf-8")
    config = ConfigManager(secret_keys={"API_TOKEN"}, env_path=env_file)
    public = config.get_public()
    assert public["API_TOKEN"] == "***"
    assert public["PUBLIC_VAL"] == "visible"


def test_get_public_masks_empty_secret_key(tmp_path: Path) -> None:
    # Masking must not depend on the value being non-empty — an unmasked empty string
    # would otherwise leak "this secret key isn't configured" to anyone viewing the UI.
    env_file = tmp_path / ".env"
    env_file.write_text("PUBLIC_VAL=visible\n", encoding="utf-8")
    config = ConfigManager(defaults={"API_TOKEN": ""}, secret_keys={"API_TOKEN"}, env_path=env_file)
    assert config.get_public()["API_TOKEN"] == "***"


def test_update_many_writes_back_and_updates_cache(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": "new"})
    assert config.get("FOO") == "new"
    assert "FOO='new'" in env_file.read_text(encoding="utf-8")


def test_update_many_rejects_invalid_key(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"in valid key": "x"})
    assert "in valid key" not in env_file.read_text(encoding="utf-8")


def test_update_many_preserves_embedded_newline_via_quoting(tmp_path: Path) -> None:
    # A multi-line value (e.g. a web-UI textarea) must round-trip intact — quoting
    # (not rejection) is what makes this safe against env-injection, see below.
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": "line1\nline2"})
    assert config.get("FOO") == "line1\nline2"

    reloaded = ConfigManager(env_path=env_file)
    assert reloaded.get("FOO") == "line1\nline2"


def test_update_many_embedded_newline_cannot_inject_a_new_key(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": "x\nBAR=injected"})

    assert config.get("FOO") == "x\nBAR=injected"
    assert config.get("BAR") == ""

    reloaded = ConfigManager(env_path=env_file)
    assert reloaded.get("FOO") == "x\nBAR=injected"
    assert reloaded.get("BAR") == ""


def test_update_many_accepts_value_ending_in_backslash(tmp_path: Path) -> None:
    # `KEY='...\'` is unreadable by python-dotenv (the trailing backslash escapes the closing
    # quote and the whole file reads back empty); the writer escapes the backslash instead.
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\nBAR=other\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": "value-ending-in-backslash\\"})

    assert config.get("FOO") == "value-ending-in-backslash\\"
    assert env_file.read_text(encoding="utf-8") == "FOO='value-ending-in-backslash\\\\'\nBAR=other\n"

    reloaded = ConfigManager(env_path=env_file)
    assert reloaded.get("FOO") == "value-ending-in-backslash\\"
    assert reloaded.get("BAR") == "other"


@pytest.mark.parametrize(
    "value",
    [
        "value-ending-in-backslash\\",
        "\\\\host\\share",
        "it's",
        'say "hi"',
        "before # after",
        "line1\nline2",
    ],
)
def test_update_many_round_trips_every_value(tmp_path: Path, value: str) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": value})

    assert config.get("FOO") == value
    assert ConfigManager(env_path=env_file).get("FOO") == value


def test_update_many_keeps_comments_and_manual_edits(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# header\nFOO=old\n\n# note\nBAR=manual\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    # A line added by hand after the last load must survive the rewrite.
    env_file.write_text("# header\nFOO=old\n\n# note\nBAR=manual\nBAZ=by-hand\n", encoding="utf-8")

    config.update_many({"FOO": "new"})

    raw = env_file.read_text(encoding="utf-8")
    assert "# header" in raw
    assert "# note" in raw
    assert "BAR=manual" in raw
    assert "BAZ=by-hand" in raw
    assert "FOO='new'" in raw


def test_update_many_appends_a_new_key_after_a_file_without_newline(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old", encoding="utf-8")
    config = ConfigManager(env_path=env_file)

    config.update_many({"BAR": "new"})

    assert env_file.read_text(encoding="utf-8") == "FOO=old\nBAR='new'\n"
    assert ConfigManager(env_path=env_file).get("BAR") == "new"


def test_update_many_drops_later_duplicates_of_an_updated_key(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=one\nKEEP=1\nFOO=two\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)

    config.update_many({"FOO": "new"})

    raw = env_file.read_text(encoding="utf-8")
    assert raw == "FOO='new'\nKEEP=1\n"
    assert ConfigManager(env_path=env_file).get("FOO") == "new"


def test_update_many_writes_nothing_when_nothing_is_left(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    config = ConfigManager(env_path=env_file)

    config.update_many({"FOO": "  ", "in valid key": "x"})

    assert not env_file.exists()


def test_new_env_file_is_created_with_0600(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    config = ConfigManager(env_path=env_file)

    config.update_many({"FOO": "new"})

    assert env_file.read_text(encoding="utf-8") == "FOO='new'\n"
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_rewrite_keeps_the_mode_of_the_existing_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    env_file.chmod(0o640)
    config = ConfigManager(env_path=env_file)

    config.update_many({"FOO": "new"})

    assert stat.S_IMODE(env_file.stat().st_mode) == 0o640


def test_symlinked_env_file_stays_a_link_and_updates_its_target(tmp_path: Path) -> None:
    real = tmp_path / "real.env"
    real.write_text("FOO=old\n", encoding="utf-8")
    link = tmp_path / ".env"
    link.symlink_to(real)
    config = ConfigManager(env_path=link)

    config.update_many({"FOO": "new"})

    assert link.is_symlink()
    assert real.read_text(encoding="utf-8") == "FOO='new'\n"
    assert config.get("FOO") == "new"


def test_save_writes_one_update_and_one_clear(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("KEEP=1\nOLD=2\nNEW=3\n", encoding="utf-8")
    config = ConfigManager(defaults={"OLD": "fallback"}, env_path=env_file)

    config.save({"NEW": "changed"}, ["OLD"])

    raw = env_file.read_text(encoding="utf-8")
    assert "OLD" not in raw
    assert "KEEP=1" in raw
    assert "NEW='changed'" in raw
    assert config.get("NEW") == "changed"
    assert config.get("OLD") == "fallback"


def test_clear_keys_does_nothing_when_the_file_is_missing(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    config = ConfigManager(defaults={"TOKEN": "default"}, env_path=env_file)

    config.clear_keys(["TOKEN"])

    assert not env_file.exists()
    assert config.get("TOKEN") == "default"


def test_broken_line_raises_at_construction(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\nB='unclosed\n", encoding="utf-8")

    with pytest.raises(EnvFileError) as excinfo:
        ConfigManager(env_path=env_file)

    assert isinstance(excinfo.value, OSError)
    assert "line 2 is not valid" in str(excinfo.value)
    assert "unclosed" not in str(excinfo.value)


def test_env_file_that_is_not_utf8_is_a_broken_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"FOO=old\nB=\xff\xfe\n")

    with pytest.raises(EnvFileError) as excinfo:
        ConfigManager(env_path=env_file)

    assert isinstance(excinfo.value, OSError)
    assert str(excinfo.value) == f"{env_file}: not valid UTF-8"

    env_file.write_bytes(b"FOO=old\n")
    config = ConfigManager(env_path=env_file)
    broken = b"FOO=new\nB=\xff\xfe\n"
    env_file.write_bytes(broken)
    future = time.time() + 5
    os.utime(env_file, (future, future))

    assert config.reload_if_stale() is False
    assert config.get("FOO") == "old"
    with pytest.raises(EnvFileError):
        config.save({"FOO": "x"}, [])
    assert env_file.read_bytes() == broken


def _touch_ahead(path: Path) -> None:
    future = time.time() + 5
    os.utime(path, (future, future))


def test_reload_of_broken_file_keeps_values_and_warns_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    env_file.write_text("FOO=new\nB='unclosed\n", encoding="utf-8")
    _touch_ahead(env_file)

    with caplog.at_level(logging.WARNING, logger="redberry_webkit.config"):
        assert config.reload_if_stale() is False
        assert config.reload_if_stale() is False

    assert config.get("FOO") == "old"
    warnings = [record.getMessage() for record in caplog.records if "is not valid" in record.getMessage()]
    assert len(warnings) == 1
    assert "unclosed" not in warnings[0]


def test_save_on_broken_file_raises_and_leaves_the_file_unchanged(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    broken = b"FOO=new\nB='unclosed\n"
    env_file.write_bytes(broken)

    with pytest.raises(EnvFileError):
        config.save({"FOO": "x"}, [])

    assert env_file.read_bytes() == broken
    assert config.get("FOO") == "old"


def test_value_that_would_be_interpolated_raises_and_writes_nothing(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("API_HOST=example\nFOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    before = env_file.read_bytes()

    with pytest.raises(EnvFileError) as excinfo:
        config.update_many({"FOO": "${API_HOST}/v1"})

    assert str(excinfo.value) == "value of FOO cannot be stored"
    assert "example" not in str(excinfo.value)
    assert env_file.read_bytes() == before
    assert config.get("FOO") == "old"


def test_replace_failure_falls_back_to_writing_in_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    real_replace = os.replace

    def failing_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:

        if Path(dst).parent == tmp_path:
            raise OSError("read-only")
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", failing_replace)

    config.update_many({"FOO": "new"})

    assert config.get("FOO") == "new"
    assert env_file.read_text(encoding="utf-8") == "FOO='new'\n"
    assert [entry.name for entry in tmp_path.iterdir()] == [".env"]


def test_update_many_skips_blank_values(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": "   "})
    assert config.get("FOO") == "old"
    assert "FOO=old" in env_file.read_text(encoding="utf-8")


def test_reload_if_stale_picks_up_external_edits(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    assert config.reload_if_stale() is False

    time.sleep(0.01)
    env_file.write_text("FOO=new\n", encoding="utf-8")
    import os

    future = time.time() + 5
    os.utime(env_file, (future, future))

    assert config.reload_if_stale() is True
    assert config.get("FOO") == "new"


def test_blank_value_means_not_set(tmp_path: Path) -> None:
    # An empty or whitespace-only value in .env falls back to the declared default.
    env_file = tmp_path / ".env"
    env_file.write_text('KEY=\nSPACES="  "\n', encoding="utf-8")
    config = ConfigManager(defaults={"KEY": "default", "SPACES": "default-spaces"}, env_path=env_file)
    assert config.get("KEY") == "default"
    assert config.get("SPACES") == "default-spaces"


def test_blank_value_returns_fallback_without_default(tmp_path: Path) -> None:
    # Without a declared default, get(key, "x") returns the fallback "x".
    env_file = tmp_path / ".env"
    env_file.write_text("EMPTY=\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    assert config.get("EMPTY", "x") == "x"


def test_blank_value_after_reload(tmp_path: Path) -> None:
    # The blank-value rule also applies after reload_if_stale().
    env_file = tmp_path / ".env"
    env_file.write_text("KEY=actual\n", encoding="utf-8")
    config = ConfigManager(defaults={"KEY": "default"}, env_path=env_file)
    assert config.get("KEY") == "actual"

    # Now overwrite .env with a blank value
    time.sleep(0.01)
    future = time.time() + 5
    env_file.write_text("KEY=\n", encoding="utf-8")
    import os

    os.utime(env_file, (future, future))
    config.reload_if_stale()

    assert config.get("KEY") == "default"


def test_clear_keys_removes_from_env_and_falls_back_to_default(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("TOKEN=secret\nKEEP=1\nEXTRA=x\n", encoding="utf-8")
    config = ConfigManager(defaults={"TOKEN": "default-token"}, env_path=env_file)

    config.clear_keys(["TOKEN", "EXTRA", "not a key"])

    assert config.get("TOKEN") == "default-token"
    assert config.get("EXTRA") == ""
    assert config.get("KEEP") == "1"
    assert "TOKEN" not in env_file.read_text(encoding="utf-8")
    config.reload_if_stale()
    assert config.get("TOKEN") == "default-token"
