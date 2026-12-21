"""Saved keys (Windows Credential Manager) with a fake keyring: no real secrets."""
import sys
import types
from argparse import Namespace

import pytest

from freefall import keystore
from freefall.cli import cmd_key
from freefall.config import Config


@pytest.fixture
def fake_keyring(monkeypatch):
    store = {}
    errors = types.ModuleType("keyring.errors")

    class PasswordDeleteError(Exception):
        pass

    errors.PasswordDeleteError = PasswordDeleteError
    kr = types.ModuleType("keyring")
    kr.get_password = lambda s, u: store.get((s, u))
    kr.set_password = lambda s, u, v: store.__setitem__((s, u), v)

    def delete(s, u):
        if (s, u) not in store:
            raise PasswordDeleteError()
        del store[(s, u)]

    kr.delete_password = delete
    kr.errors = errors
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(sys, "platform", "win32")
    for name in ("OPENROUTER_API_KEY",):
        monkeypatch.delenv(name, raising=False)
    return store


def test_saved_key_is_found_and_env_wins(fake_keyring, monkeypatch):
    cfg = Config()
    assert cfg.api_key("openrouter") is None
    assert cmd_key(Namespace(action="set", vendor="openrouter"), prompt=lambda _: " sk-or-made-up-0000000000001234 ") == 0
    assert fake_keyring[("ctrl-alt-speak", "openrouter")] == "sk-or-made-up-0000000000001234"
    assert cfg.api_key("openrouter") == "sk-or-made-up-0000000000001234"
    assert cfg.api_key_source("openrouter") == "Windows Credential Manager"
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-made-up-key-000000000000")
    assert cfg.api_key("openrouter") == "env-made-up-key-000000000000"
    assert cfg.api_key_source("openrouter") == "OPENROUTER_API_KEY"


def test_bad_input_saves_nothing_and_output_hides_key(fake_keyring, capsys):
    for bad in ("", "short", "has space in the middle of it", "tab\tinside-made-up-key-0000"):
        assert cmd_key(Namespace(action="set", vendor="openrouter"), prompt=lambda _: bad) == 1
    assert fake_keyring == {}
    # A stray Enter first must not end the prompt: the next paste still lands here.
    answers = iter(["", "", "sk-or-made-up-after-enter-0000000001"])
    assert cmd_key(Namespace(action="set", vendor="openrouter"), prompt=lambda _: next(answers)) == 0
    assert fake_keyring[("ctrl-alt-speak", "openrouter")].endswith("0001")
    fake_keyring.clear()
    cmd_key(Namespace(action="set", vendor="openrouter"), prompt=lambda _: "sk-or-made-up-secret-middle-9876")
    out = capsys.readouterr().out
    assert "secret-middle" not in out and "...9876" in out


def test_remove_and_status(fake_keyring, capsys):
    cmd_key(Namespace(action="set", vendor="gemini"), prompt=lambda _: "made-up-gemini-key-000000000")
    assert cmd_key(Namespace(action="status", vendor="gemini")) == 0
    assert "saved" in capsys.readouterr().out
    assert cmd_key(Namespace(action="remove", vendor="gemini")) == 0
    assert cmd_key(Namespace(action="remove", vendor="gemini")) == 0
    assert "nothing saved" in capsys.readouterr().out
    assert Config().api_key("gemini") is None


def test_off_windows_keys_come_only_from_env(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert keystore.get("openrouter") is None
    assert cmd_key(Namespace(action="set", vendor="openrouter"), prompt=lambda _: "x" * 20) == 2


def test_windows_doctor_fix_names_the_key_command(monkeypatch):
    from freefall.cli import doctor_fixes

    monkeypatch.setattr(sys, "platform", "win32")
    fixes = doctor_fixes([], set(), set(), Config())
    assert any("python -m freefall key set openrouter" in f for f in fixes)
    assert not any("export " in f or "Freefall.app" in f for f in fixes)


def test_a_key_pasted_several_times_is_refused(fake_keyring, capsys):
    once = "AQ.made-up-key-for-tests-only-00000000000000000000"
    answers = iter([once * 5, once])
    assert cmd_key(Namespace(action="set", vendor="gemini"), prompt=lambda _: next(answers)) == 0
    assert fake_keyring[("ctrl-alt-speak", "gemini")] == once
    assert "pasted more than once" in capsys.readouterr().err
