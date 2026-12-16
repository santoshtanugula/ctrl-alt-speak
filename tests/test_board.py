from freefall import board


def test_results_fold_into_tiles_by_task():
    results = [{"task": "sum", "passed": True, "seconds": 10, "got": {"asked": ""}},
               {"task": "sum", "passed": False, "seconds": 20, "got": {"asked": "send? | delete?"}},
               {"task": "notes-new", "passed": True, "seconds": 7.5},
               {"task": "nope", "passed": True, "seconds": 1}]
    ts = {t.key: t for t in board.tiles(results)}
    assert ts["sum"].runs == 2 and ts["sum"].passes == 1 and ts["sum"].state == "fail"
    assert ts["sum"].seconds == 15.0 and ts["sum"].asked == 2
    assert ts["notes-new"].state == "pass" and ts["cal-add"].state == "idle"
    s = board.summary(list(ts.values()))
    assert s["ran"] == 2 and s["passed"] == 1 and s["built"] == s["planned"] >= 100


def test_board_as_text_page_and_picture(tmp_path):
    ts = board.tiles([{"task": "sum", "passed": True, "seconds": 9}])
    text = board.text_list(ts)
    assert text.startswith(f"{len(ts)} of {len(ts)} built; 1 of 1 passed") and "PASS sum" in text
    page = board.write(ts, tmp_path / "b.html").read_text(encoding="utf-8")
    assert page.count('class="t ') == len(ts) and 'class="t pass"' in page and "<script" not in page
    pic = board.write(ts, tmp_path / "b.png")
    from PIL import Image

    w, h = Image.open(pic).size
    assert w > 3000 and h > 2000
