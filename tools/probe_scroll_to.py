"""No-spend probes in our own throwaway Chrome (no model calls).

  python tools/probe_scroll_to.py jump      # 1: find a named heading/link by UI Automation, ScrollIntoView
  python tools/probe_scroll_to.py address   # 2: read the address bar (ValuePattern), time a change after a click
  python tools/probe_scroll_to.py speed     # 3: spoken "chotu, scroll down" -> first changed pixels, 20 warm runs

Run with PYTHONPATH=src. Only our window is read; the address bar value stays on this PC (only
"changed" and the host are printed).
"""
from __future__ import annotations

import ctypes
import json
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from freefall import spokentest as st
from freefall import uia

P_NAME, P_TYPE, P_OFFSCREEN, P_ARIA_ROLE, P_LOCALIZED = 30005, 30003, 30022, 30101, 30004
DOCUMENT, EDIT, TEXT, HYPERLINK = 50030, 50004, 50020, 50005
SCROLL_ITEM, LEGACY, VALUE = 10017, 10018, 10002
DESCENDANTS = 4


def ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def hwnd_of(title: str) -> int:
    for _ in range(40):
        h = ctypes.windll.user32.FindWindowW(None, title)
        if h:
            return h
        time.sleep(0.25)
    raise SystemExit("our window did not open")


def page(web: st.Web, js: str):
    r = web._call("Runtime.evaluate", {"expression": js, "returnByValue": True})
    return (r.get("result") or {}).get("value")


def visible_js(kind: str, name: str) -> str:
    name = json.dumps(name)
    if kind == "heading":
        find = f"[...document.querySelectorAll('h1,h2,h3,h4')].find(h => h.textContent.trim() === {name})"
    elif kind == "hn":
        find = f"[...document.querySelectorAll('.titleline > a')].find(a => a.textContent.trim() === {name})"
    else:
        find = f"[...document.querySelectorAll('a')].find(a => a.textContent.trim() === {name})"
    return (f"(() => {{ const e = {find}; if (!e) return null; const r = e.getBoundingClientRect();"
            f" return {{y: window.scrollY, top: r.top, visible: r.bottom > 0 && r.top < innerHeight}}; }})()")


def setup():
    uia._init()
    return uia._state["uia"], uia._state["U"]


def document_of(a, hwnd):
    root = a.ElementFromHandle(hwnd)
    t0 = time.perf_counter()
    doc = root.FindFirst(DESCENDANTS, a.CreatePropertyCondition(P_TYPE, DOCUMENT))
    return root, doc, ms(t0)


def walk_count(a, doc, name: str, want_types: set[int], limit: int = 20000) -> tuple[int, float, object]:
    """How many elements a plain walk (raw view, depth first) visits before the named one."""
    t0 = time.perf_counter()
    walker = a.RawViewWalker
    stack, n = [doc], 0
    while stack and n < limit:
        el = stack.pop()
        n += 1
        try:
            if el.CurrentName == name and el.CurrentControlType in want_types:
                return n, ms(t0), el
            kids, c = [], walker.GetFirstChildElement(el)
            while c:
                kids.append(c)
                c = walker.GetNextSiblingElement(c)
            stack.extend(reversed(kids))
        except Exception:
            continue
    return n, ms(t0), None


def try_scroll(a, U, el) -> str:
    """ScrollItemPattern on the element, then its parent and first child, then the fallbacks."""
    walker = a.RawViewWalker
    tries = [("element", el)]
    try:
        tries.append(("parent", walker.GetParentElement(el)))
    except Exception:
        pass
    try:
        c = walker.GetFirstChildElement(el)
        if c:
            tries.append(("child", c))
    except Exception:
        pass
    for where, e in tries:
        try:
            p = e.GetCurrentPattern(SCROLL_ITEM)
            if p:
                p.QueryInterface(U.IUIAutomationScrollItemPattern).ScrollIntoView()
                return f"ScrollItemPattern on {where}"
        except Exception as ex:
            last = f"{type(ex).__name__}"
    try:
        p = el.GetCurrentPattern(LEGACY)
        if p:
            p.QueryInterface(U.IUIAutomationLegacyIAccessiblePattern).Select(3)   # SELFLAG_TAKEFOCUS|TAKESELECTION
            return "LegacyIAccessible Select(take focus)"
    except Exception:
        pass
    try:
        el.SetFocus()
        return "SetFocus"
    except Exception as ex:
        return f"nothing worked ({type(ex).__name__})"


def jump_one(web, a, U, hwnd, kind: str, name: str) -> dict:
    page(web, "window.scrollTo(0, 0)")
    time.sleep(0.6)
    before = page(web, visible_js(kind, name))
    t_all = time.perf_counter()
    root, doc, doc_ms = document_of(a, hwnd)
    want = {TEXT, 50000 + 0} if kind == "heading" else {HYPERLINK}
    if kind == "heading":
        want = {TEXT, 50025, 50026}           # Text, Custom, Group: what Chrome gives a heading
    t0 = time.perf_counter()
    cond = a.CreatePropertyCondition(P_NAME, name)
    hits = doc.FindAll(DESCENDANTS, cond)
    find_ms = ms(t0)
    found = []
    for i in range(hits.Length):
        e = hits.GetElement(i)
        found.append({"type": e.CurrentControlType, "aria": e.GetCurrentPropertyValue(P_ARIA_ROLE),
                      "localized": e.CurrentLocalizedControlType, "offscreen": bool(e.CurrentIsOffscreen)})
    pick = None
    for i in range(hits.Length):
        e = hits.GetElement(i)
        role = str(e.GetCurrentPropertyValue(P_ARIA_ROLE) or "")
        if (kind == "heading" and (role == "heading" or e.CurrentLocalizedControlType == "heading")) or \
                (kind != "heading" and e.CurrentControlType == HYPERLINK):
            pick = e
            break
    if pick is None and hits.Length:
        pick = hits.GetElement(0)
    walked, walk_ms, _ = walk_count(a, doc, name, {pick.CurrentControlType} if pick else want)
    how, after = "not found", None
    t1 = time.perf_counter()
    if pick is not None:
        offscreen = bool(pick.CurrentIsOffscreen)
        how = try_scroll(a, U, pick)
        scroll_ms = ms(t1)
        time.sleep(0.5)
        after = page(web, visible_js(kind, name))
    return {"name": name, "kind": kind, "find_document_ms": doc_ms, "findall_by_name_ms": find_ms,
            "matches": found, "picked_offscreen_before": offscreen if pick is not None else None,
            "plain_walk_elements": walked, "plain_walk_ms": walk_ms, "scroll_by": how,
            "scroll_call_ms": scroll_ms if pick is not None else None, "total_ms": ms(t_all),
            "before": before, "after": after}


def probe_jump():
    a, U = setup()
    out = []
    web = st.Web.open(("https://en.wikipedia.org/wiki/Hyderabad",), Path("."))
    try:
        hwnd = hwnd_of(st.WEB_WINDOW)
        far_link = page(web, "(() => { const as = [...document.querySelectorAll('#mw-content-text a')]"
                             ".filter(a => a.textContent.trim().length > 6 && !a.closest('.navbox,.reflist,.references'));"
                             " return as[Math.floor(as.length * 0.85)].textContent.trim(); })()")
        for kind, name in (("heading", "History"), ("heading", "Demographics"), ("link", far_link)):
            out.append(jump_one(web, a, U, hwnd, kind, name))
    finally:
        web.close()
    time.sleep(1)
    web = st.Web.open(("https://news.ycombinator.com/",), Path("."))
    try:
        hwnd = hwnd_of(st.WEB_WINDOW)
        title = page(web, "[...document.querySelectorAll('.titleline > a')][27].textContent.trim()")
        out.append(jump_one(web, a, U, hwnd, "hn", title))
    finally:
        web.close()
    for r in out:
        print(json.dumps(r, ensure_ascii=False))


def address_box(a, hwnd):
    root = a.ElementFromHandle(hwnd)
    cond = a.CreateAndCondition(a.CreatePropertyCondition(P_TYPE, EDIT),
                                a.CreatePropertyCondition(P_NAME, "Address and search bar"))
    return root.FindFirst(DESCENDANTS, cond)


def probe_address():
    a, U = setup()
    web = st.Web.open(("https://en.wikipedia.org/wiki/Hyderabad",), Path("."))
    try:
        hwnd = hwnd_of(st.WEB_WINDOW)
        t0 = time.perf_counter()
        box = address_box(a, hwnd)
        find_ms = ms(t0)
        vp = box.GetCurrentPattern(VALUE).QueryInterface(U.IUIAutomationValuePattern)
        reads = []
        for _ in range(20):
            t0 = time.perf_counter()
            v0 = vp.CurrentValue
            reads.append((time.perf_counter() - t0) * 1000)
        print(json.dumps({"find_address_box_ms": find_ms, "read_ms_median": round(statistics.median(reads), 2),
                          "read_ms_max": round(max(reads), 2)}))
        for i in range(5):
            page(web, "[...document.querySelectorAll('#mw-content-text p a')].filter(a => /^\\/wiki\\/[^:#]+$/"
                      f".test(new URL(a.href).pathname) && !new URL(a.href).hash)[{i * 5 + 3}].click()")
            t0 = time.perf_counter()
            v = vp.CurrentValue
            while v == v0 and time.perf_counter() - t0 < 10:
                time.sleep(0.005)
                v = vp.CurrentValue
            took = ms(t0)
            host = urlparse(v if "//" in v else "https://" + v).hostname
            print(json.dumps({"click": i + 1, "changed": v != v0, "ms_after_click": took, "host": host}))
            web._wait_loaded()
            time.sleep(0.5)
            v0 = vp.CurrentValue
    finally:
        web.close()


def probe_speed(runs: int = 20):
    """Recorded "Chotu, scroll down." into the real bar, then 3.5 s quiet, 1 warm-up + `runs` times, while
    this process grabs our Chrome window as fast as it can and notes when its pixels first change."""
    import hashlib
    import threading

    steps = []
    for _ in range(runs + 1):
        steps += [st.say("Chotu, scroll down.", "cmd"), st.quiet(3.5)]
    sc = st.Scenario("p3-scroll-speed", "instant scroll down, timed", steps, window="web", timeout=60 + 7 * runs,
                     urls=("https://en.wikipedia.org/wiki/Hyderabad",))
    root = Path.home() / ".freefall" / "spoken" / "probe3"
    voices = Path.home() / ".freefall" / "spoken" / "voices"
    st.make_voices(voices, [sc])
    changes, trace, done = [], [], threading.Event()
    BIG = 4.0                                   # mean grey change per pixel: a scroll moves the whole page

    def watch():
        last = None
        n, t_first = 0, None
        focused = False
        while not done.is_set():
            img, _ = st.grab_window(st.WEB_WINDOW)
            if img is None:
                time.sleep(0.05)
                continue
            if not focused:
                # Chrome opens with the keyboard in its address bar, where Page Down does nothing: hand
                # the keyboard to the page once (UI Automation SetFocus on the page document), as a click would.
                time.sleep(1.5)
                a, _U = setup()
                document_of(a, ctypes.windll.user32.FindWindowW(None, st.WEB_WINDOW))[1].SetFocus()
                focused = True
                continue
            w, h = img.size
            small = img.crop((0, int(h * 0.15), w, h)).convert("L").resize((160, 90))
            now = time.time()
            n += 1
            t_first = t_first or now
            if last is not None:
                diff = sum(abs(a - b) for a, b in zip(small.tobytes(), last)) / (160 * 90)
                trace.append((now, round(diff, 2)))
                if diff > BIG:
                    changes.append(now)
            last = small.tobytes()
        watch.rate = n / max(1e-6, time.time() - (t_first or time.time()))

    th = threading.Thread(target=watch, daemon=True)
    th.start()
    try:
        res = st.run_one(sc, 1, root, voices, say=lambda *a, **k: None, voice=True)
    finally:
        done.set()
        th.join(5)
    bar = [json.loads(l) for l in (root / "p3-scroll-speed-1" / "bar.jsonl").open(encoding="utf-8")]
    ends = [e["wall"] for e in bar if e["kind"] == "say_end"]
    heard = [e for e in bar if e["kind"] == "heard"]
    starts = [e for e in bar if e["kind"] == "task_start"]
    from_end, from_text, missing = [], [], 0
    for i, t_end in enumerate(ends):
        nxt = ends[i + 1] if i + 1 < len(ends) else t_end + 10
        h = [e for e in heard if t_end - 0.5 <= e["wall"] < nxt and "scroll" in e["text"].lower()]
        c = [t for t in changes if t > t_end and t < nxt]
        if not h or not c:
            missing += 1
            continue
        if i == 0:
            continue                                   # warm-up
        from_end.append((c[0] - t_end) * 1000)
        from_text.append((c[0] - h[0]["wall"]) * 1000)
        print(json.dumps({"run": i, "end_to_heard_ms": round((h[0]["wall"] - t_end) * 1000), "to_change_ms": round((c[0] - t_end) * 1000)}))

    def summary(v):
        v = sorted(v)
        return {"n": len(v), "median_ms": round(statistics.median(v)), "p95_ms": round(v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]),
                "min_ms": round(v[0]), "max_ms": round(v[-1])} if v else {}

    (root / "watch.json").write_text(json.dumps(trace), encoding="utf-8")
    print(json.dumps({"from_end_of_speech": summary(from_end), "from_text_recognised": summary(from_text),
                      "stt_ms_median": round(statistics.median([e["ms"] for e in heard if e.get("ms")] or [0])),
                      "frames_per_s_watched": round(getattr(watch, "rate", 0), 1), "runs_without_a_match": missing,
                      "tasks_started": len(starts), "ok": res.ok}))


if __name__ == "__main__":
    {"jump": probe_jump, "address": probe_address, "speed": probe_speed}[sys.argv[1]]()
