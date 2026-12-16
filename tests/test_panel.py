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
                  "wake_words": ["chotu", "mama"]}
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
