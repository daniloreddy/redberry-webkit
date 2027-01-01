from __future__ import annotations

import time
from pathlib import Path

from redberry_webkit.config import ConfigManager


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


def test_update_many_rejects_value_ending_in_backslash(tmp_path: Path) -> None:
    # Confirmed against python-dotenv directly: set_key(..., quote_mode="always") writes
    # KEY='...\' without complaint, but python-dotenv's own dotenv_values() then fails to
    # parse that line (trailing backslash reads as escaping the closing quote) and
    # silently returns an EMPTY dict for the whole file — a save ending in `\` would
    # otherwise wipe every other key's value on the next reload, not just this one.
    env_file = tmp_path / ".env"
    env_file.write_text("FOO=old\nBAR=other\n", encoding="utf-8")
    config = ConfigManager(env_path=env_file)
    config.update_many({"FOO": "value-ending-in-backslash\\"})

    assert config.get("FOO") == "old"
    raw = env_file.read_text(encoding="utf-8")
    assert "backslash" not in raw
    assert "BAR" in raw

    reloaded = ConfigManager(env_path=env_file)
    assert reloaded.get("FOO") == "old"
    assert reloaded.get("BAR") == "other"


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
