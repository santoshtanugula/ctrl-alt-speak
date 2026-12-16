"""Pictures of open-test results: one card per agent, and the table of every agent that ran it.

Both are drawn from the summary files `opentest` writes (`*.summary.json`), nothing else: a number
that is not in a summary cannot appear. A result is marked "self-reported" unless its summary says
a recording of the practice windows was handed in with it."""
from __future__ import annotations

import html
import json
from pathlib import Path

from . import opentest, skin

INK, INK_2, PAPER = (20, 26, 58), (30, 38, 80), (237, 240, 247)
VIOLET, MINT, AMBER, MUTED = (107, 77, 255), (25, 201, 154), (245, 163, 0), (150, 158, 196)
SLOTS = 6            # rows the table always shows: empty ones invite the next agent


def load(paths: list[Path]) -> list[dict]:
    """Summaries that are complete enough to rank. A file that is not one is left out, not guessed at."""
    rows = []
    for p in paths:
        try:
            d = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("test") != opentest.NAME:
            continue
        tasks, passed = d.get("tasks"), d.get("passed")
        if not (isinstance(tasks, int) and isinstance(passed, int) and 0 < tasks and 0 <= passed <= tasks):
            continue
        if not str(d.get("agent") or "").strip():
            continue
        rows.append(d)
    return rank(rows)


def rank(rows: list[dict]) -> list[dict]:
    """Best pass rate first; on a tie the faster run; then the name, so the order never wobbles."""
    return sorted(rows, key=lambda d: (-d["passed"] / d["tasks"], d.get("seconds") or 0, str(d["agent"]).lower()))


def percent(d: dict) -> int:
    return round(100 * d["passed"] / d["tasks"])


def proof(d: dict) -> str:
    return "recording handed in" if d.get("recording") else "self-reported"


def _minutes(seconds) -> str:
    if not seconds:
        return ""
    m = seconds / 60
    return f"{m:.0f} min" if m >= 10 else f"{m:.1f} min"


def _detail(d: dict) -> str:
    parts = [str(d[k]) for k in ("model", "version") if d.get(k)]
    return "  /  ".join(parts)


def _fit(draw, text: str, fnt, width: int) -> str:
    if draw.textlength(text, font=fnt) <= width:
        return text
    while text and draw.textlength(text + "…", font=fnt) > width:
        text = text[:-1]
    return text + "…"


def card(d: dict, size: tuple[int, int] = (1600, 900)):
    """One agent's result, sized for a post: the share of tasks passed, what was run, how to check it."""
    from PIL import Image, ImageDraw

    w, h = size
    k = w / 1600
    im = Image.new("RGB", size, INK)
    g = ImageDraw.Draw(im)
    pad = int(96 * k)
    f_name = skin.font("Bricolage-700", int(64 * k))
    f_huge = skin.font("Bricolage-700", int(300 * k))
    f_unit = skin.font("Bricolage-500", int(96 * k))
    f_mid = skin.font("Instrument-600", int(40 * k))
    f_small = skin.font("Instrument-500", int(30 * k))

    g.text((pad, pad), _fit(g, str(d["agent"]), f_name, w - 2 * pad), font=f_name, fill="white")
    if _detail(d):
        g.text((pad, pad + int(84 * k)), _fit(g, _detail(d), f_small, w - 2 * pad), font=f_small, fill=MUTED)

    y = int(250 * k)
    num = str(percent(d))
    g.text((pad - int(10 * k), y), num, font=f_huge, fill=MINT)
    x_unit = pad + g.textlength(num, font=f_huge) + int(6 * k)
    g.text((x_unit, y + int(168 * k)), "%", font=f_unit, fill=MINT)
    x_right = x_unit + int(150 * k)
    g.text((x_right, y + int(96 * k)), f"{d['passed']} of {d['tasks']} tasks passed", font=f_mid, fill="white")
    line2 = ", ".join(x for x in (_minutes(d.get("seconds")), str(d.get("date") or "")) if x)
    g.text((x_right, y + int(156 * k)), line2, font=f_small, fill=MUTED)
    g.text((x_right, y + int(204 * k)), proof(d), font=f_small,
           fill=MINT if d.get("recording") else AMBER)

    # the pass rate as one bar, so the share is readable without the number
    bx0, bx1, by = pad, w - pad, int(650 * k)
    bh = int(22 * k)
    g.rounded_rectangle((bx0, by, bx1, by + bh), radius=bh // 2, fill=INK_2)
    fill_to = bx0 + int((bx1 - bx0) * d["passed"] / d["tasks"])
    if fill_to - bx0 >= bh:
        g.rounded_rectangle((bx0, by, fill_to, by + bh), radius=bh // 2, fill=MINT)

    g.text((pad, h - pad - int(78 * k)), _fit(g, f"Scored on {opentest.NAME}: every task checked exactly, "
           "in practice apps.", f_small, w - 2 * pad), font=f_small, fill=PAPER)
    g.text((pad, h - pad - int(34 * k)), "Run it on your own agent: python -m freefall opentest",
           font=f_small, fill=MUTED)
    return im


def table(rows: list[dict], size: tuple[int, int] = (1600, 900)):
    """Every agent that ran the test, best first. Empty rows stay on show: the table is an invitation."""
    from PIL import Image, ImageDraw

    rows = rank(rows)[:SLOTS]
    w, h = size
    k = w / 1600
    im = Image.new("RGB", size, INK)
    g = ImageDraw.Draw(im)
    pad = int(80 * k)
    f_head = skin.font("Bricolage-700", int(60 * k))
    f_sub = skin.font("Instrument-500", int(28 * k))
    f_name = skin.font("Instrument-600", int(34 * k))
    f_small = skin.font("Instrument-500", int(24 * k))
    f_num = skin.font("Bricolage-700", int(44 * k))

    g.text((pad, pad - int(8 * k)), "Which desktop agents finish the job?", font=f_head, fill="white")
    tasks = rows[0]["tasks"] if rows else len(opentest.neutral_tasks()[0])
    g.text((pad, pad + int(72 * k)), f"{tasks} everyday tasks in practice apps, each checked exactly. "
           "Same tasks for every agent.", font=f_sub, fill=MUTED)

    top = pad + int(150 * k)
    row_h = int((h - top - pad - int(40 * k)) / SLOTS)
    x_rank, x_name = pad, pad + int(70 * k)
    x_bar0, x_bar1 = int(w * 0.50), int(w * 0.80)
    x_num = w - pad
    for i in range(SLOTS):
        y = top + i * row_h
        mid = y + row_h // 2
        if i:
            g.line((pad, y, w - pad, y), fill=INK_2, width=max(1, int(2 * k)))
        g.text((x_rank, mid), str(i + 1), font=f_name, fill=MUTED, anchor="lm")
        if i >= len(rows):
            g.text((x_name, mid), "Your agent here", font=f_name, fill=(92, 100, 150), anchor="lm")
            g.rounded_rectangle((x_bar0, mid - int(8 * k), x_bar1, mid + int(8 * k)), radius=int(8 * k),
                                outline=INK_2, width=max(1, int(2 * k)))
            continue
        d = rows[i]
        name_w = x_bar0 - x_name - int(30 * k)
        has_detail = bool(_detail(d))
        g.text((x_name, mid - (int(16 * k) if has_detail else 0)), _fit(g, str(d["agent"]), f_name, name_w),
               font=f_name, fill="white", anchor="lm")
        if has_detail:
            g.text((x_name, mid + int(22 * k)), _fit(g, _detail(d), f_small, name_w), font=f_small,
                   fill=MUTED, anchor="lm")
        g.rounded_rectangle((x_bar0, mid - int(8 * k), x_bar1, mid + int(8 * k)), radius=int(8 * k), fill=INK_2)
        to = x_bar0 + int((x_bar1 - x_bar0) * d["passed"] / d["tasks"])
        if to - x_bar0 >= int(16 * k):
            g.rounded_rectangle((x_bar0, mid - int(8 * k), to, mid + int(8 * k)), radius=int(8 * k),
                                fill=MINT if i == 0 else VIOLET)
        g.text((x_num, mid - int(12 * k)), f"{percent(d)}%", font=f_num, fill="white", anchor="rm")
        g.text((x_num, mid + int(26 * k)), f"{d['passed']} of {d['tasks']}, {proof(d)}", font=f_small,
               fill=MUTED, anchor="rm")

    g.text((pad, h - pad + int(8 * k)), "Add yours: python -m freefall opentest --agent NAME --agent-cmd \"…\"",
           font=f_small, fill=PAPER, anchor="ls")
    return im


def page(rows: list[dict]) -> str:
    """The same table as a web page (one file, no scripts), for the repository's site."""
    rows = rank(rows)
    e = html.escape
    body = []
    for i, d in enumerate(rows, 1):
        body.append(
            f"<tr><td>{i}</td><td><b>{e(str(d['agent']))}</b><small>{e(_detail(d))}</small></td>"
            f"<td><div class=bar><i style=\"width:{100 * d['passed'] / d['tasks']:.1f}%\"></i></div></td>"
            f"<td class=n><b>{percent(d)}%</b><small>{d['passed']} of {d['tasks']}, {e(proof(d))}"
            f"{', ' + e(str(d['date'])) if d.get('date') else ''}</small></td></tr>")
    for i in range(len(rows) + 1, max(SLOTS, len(rows) + 1) + 1):
        body.append(f"<tr class=open><td>{i}</td><td>Your agent here</td><td><div class=bar></div></td><td></td></tr>")
    tasks = rows[0]["tasks"] if rows else len(opentest.neutral_tasks()[0])
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Which desktop agents finish the job?</title>
<style>
body{{margin:0;background:#141A3A;color:#EDF0F7;font:17px/1.5 "Instrument Sans",system-ui,sans-serif}}
main{{max-width:60rem;margin:auto;padding:3rem 1.25rem}}
h1{{font:700 clamp(1.8rem,5vw,3rem)/1.1 "Bricolage Grotesque",system-ui,sans-serif;margin:0 0 .5rem;color:#fff}}
p{{color:#969EC4;margin:0 0 2rem;max-width:44rem}}
table{{width:100%;border-collapse:collapse}}
td{{padding:1rem .5rem;border-top:2px solid #1E2650;vertical-align:middle}}
td:first-child{{color:#969EC4;width:2rem}}
small{{display:block;color:#969EC4;font-size:.85rem}}
.bar{{height:14px;border-radius:7px;background:#1E2650;min-width:6rem}}
.bar i{{display:block;height:100%;border-radius:7px;background:#6B4DFF}}
tr:first-child .bar i{{background:#19C99A}}
.n{{text-align:right;white-space:nowrap}}.n b{{font-size:1.5rem;color:#fff}}
.open td{{color:#5C6496}}.open .bar{{background:none;outline:2px solid #1E2650;outline-offset:-2px}}
code{{background:#1E2650;padding:.15rem .4rem;border-radius:.3rem}}
@media(max-width:34rem){{td:nth-child(3){{display:none}}}}
</style>
<main>
<h1>Which desktop agents finish the job?</h1>
<p>{tasks} everyday tasks in practice apps, each checked exactly. Same tasks for every agent. Results are
self-reported unless a recording of the practice windows was handed in.</p>
<table>{''.join(body)}</table>
<p style="margin-top:2rem">Add yours: <code>python -m freefall opentest --agent NAME --agent-cmd "…"</code></p>
</main></html>
"""
