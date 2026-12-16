"""The board of 100: one tile per task (100 and a few more), green when it passed, red when it failed, grey when
it has not run yet. As a picture (PNG, for the README and posts) and as a page (HTML).

    python -m freefall hundred                    the list by group, with how many are built
    python -m freefall hundred --board out.png    the board (latest showcase results, if any)
    python -m freefall hundred --board out.html   the same as a page
"""
from __future__ import annotations

import html
import json
import statistics
from dataclasses import dataclass
from pathlib import Path

from . import skin

GROUP_COLOURS = {
    "Sheets": "#2F80ED", "Mail": "#6B4DFF", "Forms": "#9B51E0", "Files": "#F5A300", "Notes": "#19C99A",
    "Calendar": "#E5476B", "Pen": "#141A3A", "Show me": "#6B4DFF", "Reading": "#2F80ED", "Writing": "#19C99A",
    "Web": "#F5A300", "Chat": "#9B51E0", "Many apps": "#141A3A", "Safety": "#E5476B", "Settings": "#6A7194",
    "Hindi/Telugu": "#F5A300",
}
PASS, FAIL, IDLE = "#19C99A", "#E5476B", "#C9CEDB"


@dataclass
class Tile:
    key: str
    group: str
    name: str
    built: bool
    runs: int = 0
    passes: int = 0
    seconds: float | None = None
    asked: int = 0

    @property
    def state(self) -> str:
        if not self.runs:
            return "idle"
        return "pass" if self.passes == self.runs else "fail"


def tiles(results: list[dict] | None = None) -> list[Tile]:
    """The 100, in plan order, with any results folded in (several runs of a task add up)."""
    from . import hundred, showcase

    built = {t.key: t for t in showcase.build()}
    out = []
    for key, group, what in hundred.PLAN:
        t = built.get(key)
        out.append(Tile(key, group, t.name if t else what, t is not None))
    by_key = {t.key: t for t in out}
    secs: dict[str, list[float]] = {}
    for r in results or []:
        t = by_key.get(r.get("task"))
        if not t or r.get("status") == "not run":        # network down: no result, the tile stays grey
            continue
        t.runs += 1
        t.passes += bool(r.get("passed"))
        secs.setdefault(t.key, []).append(float(r.get("seconds") or 0))
        asked = (r.get("got") or {}).get("asked") or ""
        t.asked += len([q for q in asked.split(" | ") if q.strip()])
    for k, v in secs.items():
        by_key[k].seconds = round(statistics.median(v), 1)
    return out


def latest_results(folder: Path | None = None) -> tuple[list[dict] | None, Path | None]:
    folder = folder or Path.home() / ".freefall" / "showcase"
    files = sorted(folder.glob("scorecard-*.json")) if folder.exists() else []
    if not files:
        return None, None
    try:
        return json.loads(files[-1].read_text(encoding="utf-8")), files[-1]
    except (OSError, ValueError):
        return None, files[-1]


def summary(ts: list[Tile]) -> dict:
    ran = [t for t in ts if t.runs]
    secs = [t.seconds for t in ran if t.seconds is not None]
    return {"planned": len(ts), "built": sum(t.built for t in ts), "ran": len(ran),
            "passed": sum(t.state == "pass" for t in ran),
            "median_s": round(statistics.median(secs), 1) if secs else None}


def text_list(ts: list[Tile]) -> str:
    lines, group = [], None
    for t in ts:
        if t.group != group:
            group = t.group
            n = [x for x in ts if x.group == group]
            lines.append(f"\n{group}  ({sum(x.built for x in n)}/{len(n)} built)")
        mark = {"pass": "PASS", "fail": "FAIL", "idle": "    "}[t.state]
        extra = f"  {t.seconds:.0f} s" if t.seconds is not None else ""
        lines.append(f"  {mark} {t.key:18} {t.name}{extra}")
    s = summary(ts)
    head = f"{s['built']} of {s['planned']} built"
    if s["ran"]:
        head += f"; {s['passed']} of {s['ran']} passed, median {s['median_s']} s"
    return head + "\n" + "\n".join(lines)


def _wrap(draw, text, font, width, lines=2):
    words, out, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= width:
            cur = trial
        else:
            out.append(cur)
            cur = w
    out.append(cur)
    out = [x for x in out if x]
    if len(out) > lines:
        out = out[:lines]
        while draw.textlength(out[-1] + "…", font=font) > width and out[-1]:
            out[-1] = out[-1][:-1]
        out[-1] += "…"
    return out


def render_png(ts: list[Tile], title: str = "Ctrl+Alt+Speak: 100+ everyday tasks", scale: float = 1.0):
    from PIL import Image, ImageDraw

    k = scale
    cols, tw, th, gap, m = 10, 168, 104, 10, 40
    rows = (len(ts) + cols - 1) // cols
    W = int((m * 2 + cols * tw + (cols - 1) * gap) * k)
    H = int((150 + rows * (th + gap) + 70) * k)
    img = Image.new("RGB", (W, H), "#EDF0F7")
    d = ImageDraw.Draw(img)
    f_title = skin.font("Bricolage-700", int(34 * k))
    f_sub = skin.font("Instrument-500", int(17 * k))
    f_name = skin.font("Instrument-600", int(14 * k))
    f_small = skin.font("Instrument-500", int(12 * k))
    d.text((m * k, 34 * k), title, font=f_title, fill="#141A3A")
    s = summary(ts)
    sub = f"{s['built']} of {s['planned']} built with an exact check"
    sub += (f"   ·   {s['passed']} of {s['ran']} passed in the latest run, median {s['median_s']} s"
            if s["ran"] else "   ·   not run yet")
    d.text((m * k, 86 * k), sub, font=f_sub, fill="#6A7194")
    for i, (label, col) in enumerate((("passed", PASS), ("failed", FAIL), ("not run", IDLE))):
        x = W - (m + 300 - i * 100) * k
        d.ellipse((x, 92 * k, x + 12 * k, 104 * k), fill=col)
        d.text((x + 18 * k, 89 * k), label, font=f_small, fill="#6A7194")
    for n, t in enumerate(ts):
        x = (m + (n % cols) * (tw + gap)) * k
        y = (140 + (n // cols) * (th + gap)) * k
        state_col = {"pass": PASS, "fail": FAIL, "idle": IDLE}[t.state]
        d.rounded_rectangle((x, y, x + tw * k, y + th * k), int(12 * k), fill="#FFFFFF",
                            outline=state_col if t.state != "idle" else "#DCE1EC", width=max(1, int(2 * k)))
        d.rounded_rectangle((x + 10 * k, y + 12 * k, x + 38 * k, y + 17 * k), int(3 * k),
                            fill=GROUP_COLOURS.get(t.group, "#6A7194"))
        d.text((x + 44 * k, y + 7 * k), t.group, font=f_small, fill="#6A7194")
        for j, line in enumerate(_wrap(d, t.name, f_name, (tw - 20) * k)):
            d.text((x + 10 * k, y + (28 + j * 19) * k), line, font=f_name, fill="#141A3A")
        foot = {"pass": "passed", "fail": "failed", "idle": "built" if t.built else "planned"}[t.state]
        if t.seconds is not None:
            foot += f" · {t.seconds:.0f} s"
        if t.runs > 1:
            foot += f" · {t.passes}/{t.runs}"
        d.ellipse((x + 10 * k, y + (th - 22) * k, x + 20 * k, y + (th - 12) * k), fill=state_col)
        d.text((x + 26 * k, y + (th - 25) * k), foot, font=f_small, fill="#6A7194")
    d.text((m * k, H - 46 * k), "Every task runs in practice apps with made-up data and passes only on an exact "
           "check of the app's state.", font=f_small, fill="#6A7194")
    return img


def render_html(ts: list[Tile], title: str = "Ctrl+Alt+Speak: 100+ everyday tasks") -> str:
    s = summary(ts)
    sub = f"{s['built']} of {s['planned']} built with an exact check"
    sub += (f" · {s['passed']} of {s['ran']} passed in the latest run, median {s['median_s']} s"
            if s["ran"] else " · not run yet")
    cells = []
    for t in ts:
        col = {"pass": PASS, "fail": FAIL, "idle": "#DCE1EC"}[t.state]
        foot = {"pass": "passed", "fail": "failed", "idle": "built" if t.built else "planned"}[t.state]
        if t.seconds is not None:
            foot += f" · {t.seconds:.0f} s"
        cells.append(
            f'<div class="t {t.state}" style="border-color:{col}" title="{html.escape(t.key)}">'
            f'<div class="g"><i style="background:{GROUP_COLOURS.get(t.group, "#6A7194")}"></i>{html.escape(t.group)}</div>'
            f'<div class="n">{html.escape(t.name)}</div><div class="f"><b style="background:'
            f'{ {"pass": PASS, "fail": FAIL, "idle": IDLE}[t.state]}"></b>{html.escape(foot)}</div></div>')
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
body{{margin:0;background:#EDF0F7;color:#141A3A;font:15px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:32px 20px}}
h1{{font-size:30px;margin:0 0 6px}} p{{color:#6A7194;margin:0 0 22px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}}
.t{{background:#fff;border:2px solid #DCE1EC;border-radius:12px;padding:10px;min-height:84px;display:flex;flex-direction:column}}
.g{{font-size:12px;color:#6A7194;display:flex;align-items:center;gap:6px}}
.g i{{width:22px;height:5px;border-radius:3px;display:inline-block}}
.n{{font-weight:600;margin:6px 0;flex:1}}
.f{{font-size:12px;color:#6A7194;display:flex;align-items:center;gap:6px}}
.f b{{width:10px;height:10px;border-radius:50%;display:inline-block}}
</style></head><body><main><h1>{html.escape(title)}</h1><p>{html.escape(sub)}</p>
<div class="grid">{"".join(cells)}</div>
<p style="margin-top:22px">Every task runs in practice apps with made-up data and passes only on an exact check of the app's state.</p>
</main></body></html>"""


def write(ts: list[Tile], out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() in (".html", ".htm"):
        out.write_text(render_html(ts), encoding="utf-8")
    else:
        render_png(ts, scale=2.0 if out.suffix.lower() == ".png" else 1.0).save(out, optimize=True)
    return out
