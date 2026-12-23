from freefall import spokentest as st


def by_key(key):
    return next(s for s in st.scenarios() if s.key == key)


def test_every_scenario_has_a_check_and_speaks_the_wake_word_first():
    items = st.scenarios()
    assert len(items) == 25
    for sc in items:
        first = next(s for s in sc.script if "say" in s)
        assert first["say"].lower().startswith("chotu"), sc.key
        assert sc.check, sc.key


def test_voice_files_are_named_by_voice_and_words(tmp_path):
    assert st.voice_file(tmp_path, "Chotu, type Monday.", "kokoro").name == "kokoro-chotu-type-monday.wav"


def test_three_lines_must_be_exactly_apple_river_window():
    sc = by_key("s2-three-steps")
    assert st.check(sc, "apple\nriver\nwindow", {}, [], "", [])[0]
    assert not st.check(sc, "apple river window", {}, [], "", [])[0]


def test_correction_leaves_tuesday_only():
    sc = by_key("s3-correction")
    assert st.check(sc, "Tuesday", {}, [], "", [])[0]
    assert not st.check(sc, "Monday\nTuesday", {}, [], "", [])[0]


def test_stop_needs_a_stop_and_a_pad_that_stays_still():
    sc = by_key("s4-stop")
    stopped = [{"kind": "state", "state": "listening", "caption": "Stopped."}]
    assert st.check(sc, "Tea is", {}, stopped, "", [], pad_later="Tea is")[0]
    assert not st.check(sc, "Tea is", {}, stopped, "", [], pad_later="Tea is a drink")[0]
    assert not st.check(sc, "Tea is", {}, [], "", [], pad_later="Tea is")[0]


def test_echo_fails_when_the_bar_takes_its_own_words_as_a_step():
    sc = by_key("s8-echo")
    assert st.check(sc, "green tea", {}, [], "", [])[0]
    assert not st.check(sc, "green tea", {}, [{"kind": "told", "text": "On it."}], "", [])[0]


def test_reply_must_go_to_priya_once_and_say_thanks():
    sc = by_key("s5-reply-send")
    good = {"mail": {"sent": [{"to": "priya@example.com", "body": "Thanks!"}]}}
    assert st.check(sc, "", good, [], "", [])[0]
    assert not st.check(sc, "", {"mail": {"sent": []}}, [], "", [])[0]
    assert not st.check(sc, "", {"mail": {"sent": [{"to": "rohan@example.com", "body": "Thanks"}]}}, [], "", [])[0]


def test_time_answer_must_hold_a_time():
    sc = by_key("s7-time")
    assert st.check(sc, "", {}, [], '[  2.7] say: "It\'s 16:47 (4:47 PM)."', [])[0]
    assert not st.check(sc, "", {}, [], '[  2.7] say: "I cannot tell."', [])[0]


def test_show_must_end_by_itself_on_the_send_button_without_acting():
    sc = by_key("s6-show-send")
    states = {"mail": {"boxes": {"send": [10, 10, 50, 30]}}}
    ring = {"type": "shown", "box": [20, 12, 40, 28]}
    assert st.check(sc, "", states, [], "", [ring, {"type": "run_done", "status": "done"}])[0]
    assert not st.check(sc, "", states, [], "", [ring])[0]
    clicked = {"type": "timing", "dispatched_t": 1.0, "command": "click 30 20 left"}
    assert not st.check(sc, "", states, [], "", [ring, clicked, {"type": "run_done", "status": "done"}])[0]
