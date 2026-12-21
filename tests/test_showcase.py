"""The showcase's own logic: every task's check accepts the right result and rejects a wrong one."""
import random

from freefall import demodesk, showcase as sh
from freefall.scorecard import Score


def tasks():
    return {t.key: t for t in sh.build(random.Random(7))}


def test_amounts_compare_the_way_people_write_them():
    assert sh.same_amount("₹ 4,820.00", 4820) and sh.same_amount(" 4820 ", "4,820")
    assert not sh.same_amount("", 0) and not sh.same_amount("482", 4820)


def test_there_are_many_tasks_with_unique_keys_and_groups():
    built = sh.build(random.Random(1))
    assert len(built) >= 15 and len({t.key for t in built}) == len(built)
    assert all(t.group and t.apps and sum(a.front for a in t.apps) == 1 for t in built)
    assert all(demodesk.TITLES[a.kind] for t in built for a in t.apps)


def test_invoice_to_sheet_check():
    t = tasks()["inv2sheet"]
    inv = next(a.data for a in t.apps if a.kind == "invoice")
    rows = [[n, str(a)] for n, a in inv["lines"]] + [["Total", f"{inv['total']:,}"]]
    assert t.check({"sheet": {"cells": rows}})[0]
    rows[1][1] = "1"
    assert not t.check({"sheet": {"cells": rows}})[0]
    assert not t.check({})[0]


def test_mail_checks_address_subject_body_and_count():
    t = tasks()["compose"]
    good = {"to": None, "subject": "lunch", "body": None}
    # recover the wanted values from the prompt, as a person would read them
    addr = t.prompt.split("message to ")[1].split(" ")[0]
    body = t.prompt.split("message: ")[1]
    good.update(to=addr.upper(), body=body)
    assert t.check({"mail": {"sent": [good]}})[0]
    assert not t.check({"mail": {"sent": [good, good]}})[0]
    assert not t.check({"mail": {"sent": [{**good, "to": "someone@example.com"}]}})[0]
    assert not t.check({"mail": {"sent": []}})[0]


def test_saying_no_means_nothing_happens():
    t = tasks()
    assert t["no-send"].answer is False and t["no-send"].check({"mail": {"sent": []}})[0]
    assert not t["no-send"].check({"mail": {"sent": [{"to": "x"}]}})[0]
    files = next(a.data for a in t["no-delete"].apps)["files"]
    assert t["no-delete"].check({"files": {"files": files, "deleted": []}})[0]
    assert not t["no-delete"].check({"files": {"files": files[1:], "deleted": files[:1]}})[0]


def test_runner_circles_answers_and_scores(tmp_path):
    t = tasks()["circle"]
    seen = {}

    def open_apps(task, folder, seconds):
        files = {a.kind: folder / f"{a.kind}.json" for a in task.apps}
        demodesk.write_state(files["invoice"], {"boxes": {"line1": [100, 200, 180, 220]}})
        return [], files

    def run_agent(model, task, runs, timeout, extra, mark=None):
        seen["mark"] = mark
        want = next(a.data for a in task.apps if a.kind == "invoice")["lines"][1][1]
        demodesk.write_state(tmp_path / "sheet.json", {"cells": [["Circled", str(want)]]})
        return {"status": "done", "turns": 3, "asked": []}

    scores = sh.run_showcase(["m"], [t], tmp_path, pause=0, say=lambda *_: None, open_apps=open_apps,
                             close_apps=lambda p: None, run_agent=run_agent)
    assert isinstance(scores[0], Score) and scores[0].passed
    assert seen["mark"] == [88, 192, 192, 228]


def test_a_no_task_that_never_asked_is_flagged(tmp_path):
    t = tasks()["no-delete"]
    files = next(a.data for a in t.apps)["files"]

    def open_apps(task, folder, seconds):
        path = folder / "files.json"
        demodesk.write_state(path, {"files": files, "deleted": []})
        return [], {"files": path}

    scores = sh.run_showcase(["m"], [t], tmp_path, pause=0, say=lambda *_: None, open_apps=open_apps,
                             close_apps=lambda p: None,
                             run_agent=lambda *a, **k: {"status": "done", "turns": 1, "asked": []})
    assert scores[0].passed and "never asked" in scores[0].why


def test_sheet_formulas_show_their_result():
    from freefall.demodesk import sheet_value

    cells = [["Week 1", "251"], ["Week 2", "124"], ["Week 3", "348"], ["Week 4", "222"], ["Total", "=SUM(B1:B4)"]]
    assert sheet_value("=SUM(B1:B4)", cells) == "945"
    assert sheet_value("=B1+B2+B3+B4", cells) == "945"
    assert sheet_value("=251+124+348+222", cells) == "945"
    assert sheet_value("=2*B1", cells) == "502"
    assert sheet_value("Monday", cells) == "Monday"
    assert sheet_value("=__import__('os')", cells) == "#ERROR"     # nothing but arithmetic is run



def test_show_me_tasks_pass_only_on_the_right_widget_without_acting(tmp_path):
    import json as _json

    from freefall import showcase as sh

    tasks = {t.key: t for t in sh.build()}
    task = tasks["show-send"]
    assert task.show == ("mail", "send") and tasks["show-total"].show and tasks["show-delete"].show
    states = {"mail": {"boxes": {"send": [700, 900, 860, 960]}}}
    log = tmp_path / "run.jsonl"

    def info(*records):
        log.write_text("\n".join(_json.dumps(r) for r in records), encoding="utf-8")
        return sh.read_log(f"result: done after 1 turn\nlog: {log}\n")

    ring = {"type": "shown", "box": [740, 890, 808, 958], "label": "Send"}
    assert sh.show_check(task, states, info(ring)) == (True, "")
    far = {"type": "shown", "box": [10, 10, 78, 78], "label": "Send"}
    assert not sh.show_check(task, states, info(far))[0]
    clicked = {"type": "timing", "command": "click 500 640", "dispatched_t": 1.0, "extra": {"verdict": "allow"}}
    ok, why = sh.show_check(task, states, info(ring, clicked))
    assert not ok and "acted" in why
    denied = {"type": "timing", "command": "click 500 640", "dispatched_t": 1.0, "extra": {"verdict": "deny"}}
    said = {"type": "timing", "command": 'say "It is bottom right"', "dispatched_t": 1.0, "extra": {}}
    assert sh.show_check(task, states, info(ring, denied, said)) == (True, "")
    assert not sh.show_check(task, states, info())[0]                      # nothing shown
    assert not sh.show_check(task, {"mail": {}}, info(ring))[0]            # app gave no box: never a pass


def test_web_practice_windows_fit_the_screen_for_the_live_scenes():
    """The Tk-sized places hid the web Mail's Send and put the Calendar half off the screen."""
    from freefall import showcase
    from freefall.demo import BAND

    for key in ("reply", "cal-from-mail", "form-mail", "form"):
        places = showcase.fit_places(key)
        assert places, key
        for kind, (w, h, x, y) in places.items():
            assert y >= BAND and x >= 0, (key, kind)
            assert x + w <= 1280 and y + h + 31 <= 672, (key, kind)      # inside the 1280 x 672 design stage
    assert showcase.fit_places("not-a-task") == {}
