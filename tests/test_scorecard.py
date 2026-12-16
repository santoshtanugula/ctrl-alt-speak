"""The scorecard: fixed tasks, exact checks. The real pads are exercised on Windows CI."""
import json
import random
import sys
from pathlib import Path

import pytest

from freefall import scorecard as sc
from freefall.cli import main


def test_five_tasks_with_fresh_tokens_each_run():
    one, two = sc.build_tasks(random.Random(1)), sc.build_tasks(random.Random(2))
    assert [t.key for t in one] == ["type", "switch", "replace", "append", "read"]
    assert one[0].expect != two[0].expect
    for t in one:
        assert "pad" in t.expect and sum(p.front for p in t.pads) == 1
        assert sc.TITLE in t.prompt


def test_the_read_task_never_puts_the_code_in_the_prompt():
    t = sc.build_tasks(random.Random(3))[4]
    assert t.expect["pad"] not in t.prompt  # the model has to read it off the screen


def test_check_is_exact_but_forgives_trailing_blank_space():
    assert sc.check({"pad": "amber-1234"}, {"pad": "amber-1234\n"}) == (True, "")
    assert sc.check({"pad": "line one\nx"}, {"pad": "line one\r\nx  \n"})[0]
    ok, why = sc.check({"pad": "amber-1234"}, {"pad": "amber-1234amber-1234"})
    assert not ok and "test pad holds" in why
    ok, why = sc.check({"pad": "a", "decoy": ""}, {"pad": "a", "decoy": "a"})
    assert not ok and "decoy window" in why
    assert not sc.check({"pad": "a"}, {})[0]


def test_parse_run_reads_status_turns_and_log_tokens(tmp_path):
    log = tmp_path / "s.jsonl"
    log.write_text("\n".join([
        json.dumps({"type": "turn_done", "input_tokens": 1000, "output_tokens": 40}),
        "not json",
        json.dumps({"type": "turn_done", "input_tokens": 1200, "output_tokens": None}),
        json.dumps({"type": "other", "input_tokens": 9}),
    ]))
    out = f"[ 9.1] result: done after 2 turn(s), 5 command(s)\nlog: {log}\n"
    assert sc.parse_run(out) == {"status": "done", "turns": 2, "tokens_in": 2200, "tokens_out": 40}
    bad = sc.parse_run("Traceback\nValueError: boom")
    assert bad["status"] == "error" and "boom" in bad["why"]


def _fake_run(tmp_path, typed):
    opened, closed = [], []

    def open_pads(task, folder, seconds):
        files = {}
        for p in task.pads:
            files[p.key] = folder / f"{task.key}-{p.key}.txt"
            files[p.key].write_text(p.text)
        opened.append(task.key)
        return [task.key], files

    def run_agent(model, prompt, runs_dir, timeout, extra, only_windows=None):
        assert only_windows, "a live scorecard run must name its own windows"
        task = next(t for t in tasks if t.prompt == prompt)
        (tmp_path / f"{task.key}-pad.txt").write_text(typed(task))
        return {"status": "done", "turns": 2, "tokens_in": 10, "tokens_out": 1}

    tasks = sc.build_tasks(random.Random(5))
    scores = sc.run_scorecard(["m:one"], tasks, tmp_path, pause=0, say=lambda *_: None, open_pads=open_pads,
                              close_pads=closed.append, run_agent=run_agent)
    return tasks, scores, opened, closed


def test_run_scorecard_passes_only_exact_results_and_always_closes_pads(tmp_path, monkeypatch):
    monkeypatch.setattr(sc.time, "sleep", lambda _s: None)
    tasks, scores, opened, closed = _fake_run(tmp_path, lambda t: t.expect["pad"])
    assert all(s.passed for s in scores) and len(scores) == 5
    assert opened == [t.key for t in tasks] and len(closed) == 5

    # An agent that says "done" but typed twice, or left the old draft in, fails.
    tasks, scores, _, closed = _fake_run(tmp_path, lambda t: t.expect["pad"] * 2)
    assert not any(s.passed for s in scores) and all(s.status == "done" for s in scores)
    assert len(closed) == 5
    text = sc.table(scores)
    assert "m:one: 0/5 passed" in text and "FAIL" in text and "wanted" in text
    saved = json.loads(sc.save(scores, tmp_path).read_text())
    assert saved[0]["model"] == "m:one" and saved[0]["passed"] is False


def test_setup_failure_is_a_failed_score_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(sc.time, "sleep", lambda _s: None)

    def boom(task, folder, seconds):
        raise RuntimeError("the test window did not come to the front")

    scores = sc.run_scorecard(["m"], sc.build_tasks()[:1], tmp_path, pause=0, say=lambda *_: None, open_pads=boom,
                              run_agent=lambda *a: pytest.fail("must not run the agent without its windows"))
    assert not scores[0].passed and scores[0].status == "setup"


def test_cli_lists_tasks_without_live_and_refuses_bad_input(capsys):
    assert main(["scorecard", "--model", "openrouter:x/y"]) == 0
    out = capsys.readouterr().out
    assert "add --live" in out and "switch" in out and "openrouter:x/y" in out
    assert main(["scorecard", "--tasks", "nope"]) == 2
    assert main(["scorecard", "--live", "--yes-live", "--model", "fake:demo"]) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="real windows")
def test_real_pads_open_prefilled_with_the_right_one_in_front(tmp_path):
    pytest.importorskip("tkinter")
    from freefall import winplatform as wp

    task = sc.build_tasks(random.Random(7))[4]  # source pad in front, holding the code
    procs, files = sc.open_pads(task, tmp_path, 40)
    try:
        assert wp.foreground_window()[0] == sc.SOURCE
        assert files["source"].read_text(encoding="utf-8") == task.expect["source"]
        assert files["pad"].read_text(encoding="utf-8") == ""
    finally:
        sc.close_pads(procs)
    assert all(p.poll() is not None for p in procs)
