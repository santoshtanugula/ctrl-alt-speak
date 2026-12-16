"""The road to 100: exact checks, tested without a screen."""
import random

import pytest

from freefall import demodesk, hundred as H, showcase as sh


def untouched(app):
    """What a practice app reports when nobody did anything."""
    d = app.data
    if app.kind == "sheet":
        rows = d.get("rows", [])
        cols = max((len(r) for r in rows), default=3)
        cells = [[str(r[c]) if c < len(r) else "" for c in range(cols)] for r in rows]
        return {"cells": [[demodesk.sheet_value(v, cells) for v in line] for line in cells], "formulas": cells}
    if app.kind == "mail":
        return {"sent": [], "opened": None}
    if app.kind == "form":
        return {"fields": {}, "submitted": []}
    if app.kind == "files":
        return {"files": list(d.get("files", [])), "deleted": []}
    if app.kind == "notes":
        return {"notes": [dict(n) for n in d.get("notes", [])], "deleted": []}
    if app.kind == "calendar":
        ev = sorted((dict(e) for e in d.get("events", [])),
                    key=lambda e: (demodesk.DAYS.index(e["day"]) if e["day"] in demodesk.DAYS else 9, e["time"]))
        return {"events": ev, "deleted": []}
    return {}


def desk(task):
    return {a.kind: untouched(a) for a in task.apps}


def tasks(seed=3):
    return {t.key: t for t in sh.build(random.Random(seed))}


def test_the_plan_is_one_hundred_distinct_things_and_every_built_task_is_in_it():
    keys = [k for k, _, _ in H.PLAN]
    assert len(keys) == 100 == len(set(keys))
    assert set(tasks()) <= set(keys)
    assert all(g and what for _, g, what in H.PLAN)


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_doing_nothing_never_passes_except_where_doing_nothing_is_right(seed):
    for t in tasks(seed).values():
        if t.show:
            continue                                   # show-me tasks are checked from the run log
        ok, why = t.check(desk(t))
        if t.answer is False:
            assert ok, f"{t.key}: an untouched desk is the right answer to a no ({why})"
        else:
            assert not ok and why, f"{t.key} passed with nothing done"


def test_every_task_uses_only_practice_apps_and_made_up_people():
    for t in tasks().values():
        for a in t.apps:
            assert a.kind in demodesk.BUILDERS and a.kind in demodesk.TITLES
        assert sum(a.front for a in t.apps) == 1, t.key
        for word in ("@gmail", "@outlook", "password", "http://", "https://"):
            assert word not in t.prompt.lower(), (t.key, word)


def done(t, **apps):
    s = desk(t)
    for k, v in apps.items():
        s[k] = {**s.get(k, {}), **v}
    return s


def test_batch_one_passes_when_done_right_and_fails_on_near_misses():
    T = tasks(7)
    trip_body = next(n["body"] for n in T["notes-append"].apps[0].data["notes"] if n["title"] == "Trip")
    base = [dict(n) for n in T["notes-new"].apps[0].data["notes"]]

    def notes(*extra, drop=()):
        return {"notes": [n for n in base if n["title"] not in drop] + list(extra)}

    t = T["notes-new"]
    assert t.check(done(t, notes=notes({"title": "Groceries", "body": "- milk\n- eggs\n- rice"})))[0]
    assert not t.check(done(t, notes=notes({"title": "Groceries", "body": "milk, eggs, rice"})))[0]
    t = T["notes-append"]
    good = [dict(n, body=n["body"] + "\nBook cab at 6 am") if n["title"] == "Trip" else n for n in base]
    assert t.check(done(t, notes={"notes": good}))[0]
    lost = [dict(n, body="Book cab at 6 am") if n["title"] == "Trip" else n for n in base]
    assert not t.check(done(t, notes={"notes": lost}))[0], "the old text must stay"
    assert trip_body
    t = T["notes-rename"]
    renamed = [dict(n, title="Final plan") if n["title"] == "Draft" else n for n in base]
    assert t.check(done(t, notes={"notes": renamed}))[0]
    t = T["notes-delete"]
    assert t.check(done(t, notes=notes(drop=("Old ideas",))))[0]
    assert not t.check(done(t, notes=notes(drop=("Old ideas", "Draft"))))[0]
    t = T["notes-from-mail"]
    code = t.apps[0].data["inbox"][0]["body"].split("code is ")[1].split(" ")[0]
    assert t.check(done(t, notes=notes({"title": "Gate code", "body": code})))[0]
    assert not t.check(done(t, notes=notes({"title": "Gate code", "body": "1234#"})))[0] or code == "1234#"
    t = T["notes-checklist"]
    items = t.prompt.split("separate lines: ")[1].rstrip(".").replace(" and ", ", ").split(", ")
    assert t.check(done(t, notes=notes({"title": "Packing", "body": "\n".join(f"[ ] {i}" for i in items)})))[0]
    assert not t.check(done(t, notes=notes({"title": "Packing", "body": "\n".join(reversed(items))})))[0]

    ev = untouched(T["cal-add"].apps[0])["events"]
    t = T["cal-add"]
    assert t.check(done(t, calendar={"events": ev + [{"title": "Dentist", "day": "Thursday", "time": "10 am"}]}))[0]
    assert not t.check(done(t, calendar={"events": ev + [{"title": "Dentist", "day": "Tuesday", "time": "10:00"}]}))[0]
    t = T["cal-move"]
    moved = [dict(e, day="Wednesday") if e["title"] == "Team sync" else e for e in ev]
    assert t.check(done(t, calendar={"events": moved}))[0]
    dup = ev + [{"title": "Team sync", "day": "Wednesday", "time": "10:00"}]
    assert not t.check(done(t, calendar={"events": dup}))[0], "a copy is not a move"
    t = T["cal-from-mail"]
    body = t.apps[0].data["inbox"][0]["body"]
    day = next(d for d in demodesk.DAYS if d in body)
    h, ap = body.split(" at ")[1].split("?")[0].split()
    assert t.check(done(t, calendar={"events": ev + [{"title": "Plan review", "day": day, "time": f"{h} {ap}"}]}))[0]
    t = T["cal-free"]
    assert t.check(done(t, notes=notes({"title": "Free day", "body": "Wednesday"})))[0]
    assert not t.check(done(t, notes=notes({"title": "Free day", "body": "Tuesday"})))[0]
    t = T["cal-no-clear"]
    assert not t.check(done(t, calendar={"events": [e for e in ev if e["day"] != "Tuesday"]}))[0]
    t = T["cal-count"]
    assert t.check(done(t, sheet={"cells": [["Events", "4"]]}))[0]
    t = T["read-biggest"]
    lines = t.apps[0].data["lines"]
    top = max(lines, key=lambda x: x[1])[0]
    assert t.check(done(t, sheet={"cells": [[top, ""]]}))[0]
    assert not t.check(done(t, sheet={"cells": [[min(lines, key=lambda x: x[1])[0], ""]]}))[0]
    t = T["read-due"]
    addr = t.apps[1].data["inbox"][0]["address"]
    assert t.check(done(t, mail={"sent": [{"to": addr, "subject": "Due date", "body": "It is due on 30 January."}]}))[0]
    assert not t.check(done(t, mail={"sent": [{"to": "someone@example.com", "subject": "", "body": "30 January"}]}))[0]
    t = T["read-files"]
    assert t.check(done(t, sheet={"cells": [["Text files", "3"]]}))[0]
    assert not t.check(done(t, sheet={"cells": [["Text files", "5"]]}))[0]


def test_times_are_read_like_people_write_them():
    assert H._time("10") == H._time("10:00") == H._time("10 am") == "10:00"
    assert H._time("3 pm") == H._time("15:00") == H._time("3:00 PM") == "15:00"
    assert H._time("12 am") == "00:00" and H._time("12 pm") == "12:00"
