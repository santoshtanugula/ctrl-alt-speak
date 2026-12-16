"""The settings panel's logic (no screen needed)."""
from freefall import panel


def files(tmp_path):
    return {"settings_file": tmp_path / "settings.json", "wake_file": tmp_path / "wake.json",
            "voice_file": tmp_path / "voice.json"}


def test_defaults_then_every_change_is_saved(tmp_path):
    f = files(tmp_path)
    st = panel.load_state(**f)
    assert st["speed"] == "balanced" and st["instructions"] == "" and st["wake_words"] == []
    assert panel.apply({"speed": "fast", "instructions": "Write in British English.", "voice": "bm_george",
                        "wake_words": ["chotu", " mama ", ""]}, **f) == []
    st = panel.load_state(**f)
    assert st == {"speed": "fast", "instructions": "Write in British English.", "voice": "bm_george",
                  "wake_words": ["chotu", "mama"], "type_key": "ctrl+space"}
    assert panel.apply({"type_key": "Ctrl + Alt + T"}, **f) == []
    assert panel.load_state(**f)["type_key"] == "ctrl+alt+t"
    assert panel.apply({"type_key": "shift+a"}, **f)                 # shift alone would eat capitals
    assert panel.apply({"type_key": ""}, **f) == [] and panel.load_state(**f)["type_key"] == "off"
    assert panel.apply({"wake_words": ["mama"]}, **f) == []          # chotu removed
    assert panel.load_state(**f)["wake_words"] == ["mama"]
    assert panel.apply({"voice": "windows"}, **f) == []
    assert panel.load_state(**f)["voice"] == "windows"


def test_problems_are_said_in_plain_words_and_nothing_bad_is_saved(tmp_path):
    f = files(tmp_path)
    panel.apply({"wake_words": ["chotu"]}, **f)
    assert panel.apply({"wake_words": []}, **f) == ["keep at least one wake word, or the bar cannot hear you"]
    assert panel.load_state(**f)["wake_words"] == ["chotu"]
    probs = panel.apply({"wake_words": ["ab"]}, **f)
    assert probs and "3 letters" in probs[0]
    assert panel.load_state(**f)["wake_words"] == ["chotu"]
    assert panel.apply({"speed": "warp"}, **f)
    assert panel.apply({"voice": "klingon"}, **f) == ["unknown voice 'klingon'"]
    assert panel.load_state(**f)["speed"] == "balanced"


def test_type_key_is_read_like_a_person_writes_it():
    from freefall.settings import parse_key

    assert parse_key("ctrl+space") == (0x0002, 0x20, "Ctrl + Space")
    assert parse_key("Ctrl + Alt + T") == (0x0003, ord("T"), "Ctrl + Alt + T")
    assert parse_key("win+shift+f9")[1] == 0x78
    for bad in ("space", "shift+k", "ctrl+", "hyper+k", "ctrl+banana"):
        assert parse_key(bad) is None, bad
