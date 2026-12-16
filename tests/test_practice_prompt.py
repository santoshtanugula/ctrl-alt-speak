from freefall.brain.prompt import PRACTICE_NOTE, platform_prompt, system_prompt


def test_a_practice_prompt_never_teaches_start_or_switching_and_says_to_stop(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    p = system_prompt(practice=True)
    assert PRACTICE_NOTE in p
    assert "press windows opens Start" not in p and "alt+tab switches apps" not in p
    assert "If a window the task needs is gone, say so" in p and "do not go looking for it" in p


def test_the_users_own_runs_keep_the_shortcuts(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    p = system_prompt()
    assert "press windows opens Start" in p and PRACTICE_NOTE not in p
