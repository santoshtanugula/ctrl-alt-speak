"""Open-test pictures: only what a summary file says can appear, and the order is the measured one."""
import json

from freefall import league, opentest


def summ(agent, passed, tasks=86, **more):
    return {"test": opentest.NAME, "agent": agent, "date": "2026-12-17", "tasks": tasks, "passed": passed,
            "rate": round(passed / tasks, 3), "left_out": 16, "seconds": 3000.0, **more}


def test_only_real_summaries_are_ranked(tmp_path):
    good = tmp_path / "a.summary.json"
    good.write_text(json.dumps(summ("Agent A", 60)), encoding="utf-8")
    other_test = tmp_path / "b.summary.json"
    other_test.write_text(json.dumps({**summ("Agent B", 86), "test": "some other test"}), encoding="utf-8")
    more_than_all = tmp_path / "c.summary.json"
    more_than_all.write_text(json.dumps(summ("Agent C", 90)), encoding="utf-8")
    broken = tmp_path / "d.summary.json"
    broken.write_text("{not json", encoding="utf-8")
    nameless = tmp_path / "e.summary.json"
    nameless.write_text(json.dumps(summ(" ", 50)), encoding="utf-8")
    rows = league.load([good, other_test, more_than_all, broken, nameless, tmp_path / "missing.json"])
    assert [d["agent"] for d in rows] == ["Agent A"]


def test_best_pass_rate_first_then_the_faster_run():
    rows = league.rank([summ("slow", 70, seconds=900), summ("low", 40), summ("fast", 70, seconds=600),
                        summ("small but perfect", 10, tasks=10)])
    assert [d["agent"] for d in rows] == ["small but perfect", "fast", "slow", "low"]


def test_a_result_is_self_reported_unless_a_recording_came_with_it():
    assert league.proof(summ("a", 1)) == "self-reported"
    assert league.proof(summ("a", 1, recording="practice-windows.mp4")) == "recording handed in"


def test_the_card_and_the_table_are_drawn_at_post_size():
    rows = [summ("Ctrl+Alt+Speak", 71, model="qwen4-35b-a3b", version="0.9"), summ("Another agent", 40)]
    assert league.card(rows[0]).size == (1600, 900)
    full, empty = league.table(rows), league.table([])
    assert full.size == empty.size == (1600, 900)
    assert full.tobytes() != empty.tobytes()
    longer = league.card(summ("x" * 300, 0))                 # a very long name and a zero never break the drawing
    assert longer.size == (1600, 900)


def test_the_page_escapes_names_and_keeps_open_rows():
    text = league.page([summ("<script>alert(1)</script>", 43)])
    assert "<script>" not in text and "&lt;script&gt;" in text
    assert "50%" in text and "43 of 86, self-reported" in text
    assert text.count("Your agent here") == league.SLOTS - 1
