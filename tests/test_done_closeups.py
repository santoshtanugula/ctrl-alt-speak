"""The final done check reads exact values: close-ups of the windows the agent worked in, and a
self-check wording, go with it."""
import asyncio
import io

from PIL import Image

from freefall.brain import loop as L
from freefall.capture.capturer import Capturer
from freefall.types import DisplayGeometry, Frame


def _jpeg(w, h):
    b = io.BytesIO(); Image.new("RGB", (w, h), (200, 200, 200)).save(b, "JPEG"); return b.getvalue()


class _Backend:
    name = "fake"

    def __init__(self):
        self.asked = []

    def grab(self, display, max_edge):
        self.asked.append(max_edge)
        return Image.new("RGB", (1920, 1080), (255, 255, 255))


class _Clock:
    def now(self):
        return 1.0


def test_closeups_are_full_resolution_crops_of_the_boxes():
    disp = DisplayGeometry(display_id=0, x=0, y=0, width_pt=1920, height_pt=1080, scale=1.0, is_main=True)
    be = _Backend()
    cap = Capturer(be, disp, _Clock())
    out = cap.closeups([(100, 100, 700, 500), (1900, 1060, 2400, 1400), (5, 5, 5, 9)])
    assert be.asked and be.asked[0] >= 1920          # not shrunk to the 1280 px screen picture
    assert [(f.width, f.height) for f in out] == [(600, 400)]   # off-screen and empty boxes left out
    assert out[0].label == "close-up"


def test_the_final_done_check_gets_closeups_and_the_self_check():
    from test_brain import make  # the suite's own fake brain
    brain, *_ = make(["done\n"], dry_run=False)
    brain.task = "Copy the invoice lines into the sheet."
    brain.front_id = lambda: 42
    brain.foreground = lambda: ("Demo Sheet", "python")
    asked = []
    brain.closeups = lambda ids: asked.append(ids) or [Frame(_jpeg(600, 400), 600, 400, 0.0, label="close-up")]
    brain._worked_in()
    brain._wrote = ["4150"]                          # it typed a number: exact values matter
    seen = {}

    async def decide(questions, *, text, images=()):
        seen["text"], seen["images"] = text, list(images)
        return None
    brain._decide = decide
    brain.ring.newest = lambda: Frame(_jpeg(1280, 720), 1280, 720, 0.0)
    brain._settle = lambda: asyncio.sleep(0)
    asyncio.run(brain._verify_done("Done."))
    assert asked and all(a == [42] for a in asked)          # taken again until the window is steady
    assert seen["images"][-1].label == "close-up"
    assert "character by character" in seen["text"]
    assert "Demo Sheet" not in seen["text"]          # no window titles go to the judge


def test_no_closeups_without_a_provider_or_any_work():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    assert brain._closeup_pictures() == []
    brain.closeups = lambda ids: (_ for _ in ()).throw(RuntimeError("boom"))
    brain._worked_ids = {"x": 1}
    assert brain._closeup_pictures() == []           # a failed grab never blocks the done check


def test_runs_that_wrote_no_values_get_the_plain_check():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain._worked_ids = {"Notes": 1}
    assert not brain._writes_values()                 # a delete or a show-me: nothing typed
    brain._wrote = ["Final plan"]
    assert not brain._writes_values()                 # a rename in one window: no digits, nothing copied
    brain._wrote = ["Room 4"]
    assert brain._writes_values()                     # digits
    brain._wrote = ["<paste>"]
    assert brain._writes_values()                     # pasted from somewhere
    brain._wrote, brain._worked_ids = ["Website copy"], {"Billing": 1, "Sheets": 2}
    assert brain._writes_values()                     # typed after reading another window


def test_the_plain_check_has_no_closeups_or_self_check():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain.task = "Delete the note Old ideas."
    brain.front_id = lambda: 42
    brain.foreground = lambda: ("Demo Notes", "python")
    asked = []
    brain.closeups = lambda ids: asked.append(ids) or []
    brain._worked_in()
    seen = {}

    async def decide(questions, *, text, images=()):
        seen["text"], seen["images"] = text, list(images)
        return None
    brain._decide = decide
    brain.ring.newest = lambda: Frame(_jpeg(1280, 720), 1280, 720, 0.0)
    brain._settle = lambda: asyncio.sleep(0)
    asyncio.run(brain._verify_done("Done."))
    assert asked == [] and "character by character" not in seen["text"]


def test_a_rename_is_not_asked_to_find_the_old_value():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain.task = 'In the "Demo Files" window, rename report-draft.txt to report-2026.txt.'
    assert "do not look for it" in brain._self_check()
    brain.task = "Copy the three amounts from the invoice into column B."
    assert "where it came from" in brain._self_check()


def test_a_rename_in_one_window_gets_the_plain_check_even_with_digits():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain.task = 'In the "Demo Files" window, rename report-draft.txt to report-2026.txt.'
    brain._worked_ids, brain._wrote = {"Files": 1}, ["report-2026.txt"]
    assert not brain._writes_values()
    brain._worked_ids = {"Files": 1, "Sheet": 2}                # copied from another window: exact values matter
    assert brain._writes_values()


def test_the_overlapped_early_check_reads_exact_values_too():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain.task = "Copy the invoice lines into the sheet."
    brain.front_id = lambda: 42
    brain.foreground = lambda: ("Demo Sheet", "python")
    brain.closeups = lambda ids: [Frame(_jpeg(600, 400), 600, 400, 0.0, label="close-up")]
    brain._worked_in()
    brain._wrote = ["4550"]
    seen = {}

    async def decide(questions, *, text, images=()):
        seen["text"], seen["images"] = text, list(images)
        return None
    brain._decide = decide
    brain.ring.newest = lambda: Frame(_jpeg(1280, 720), 1280, 720, 0.0)
    asyncio.run(brain._early_done())
    assert seen["images"][-1].label == "close-up" and "character by character" in seen["text"]


def test_closeups_wait_until_the_window_stops_changing():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain._worked_ids = {"Sheet": 42}
    shots = iter([b"B1", b"B1B2", b"B1B2B3B4", b"B1B2B3B4"])
    brain.closeups = lambda ids: [Frame(next(shots), 600, 400, 0.0, label="close-up")]
    got = asyncio.run(brain._steady_closeups(gap_s=0))
    assert got[0].jpeg == b"B1B2B3B4"


def test_text_the_user_dictated_gets_the_value_check():
    from test_brain import make
    brain, *_ = make(["done\n"], dry_run=False)
    brain._worked_ids = {"Notes": 1}
    brain.task = "Make a new note titled Shopping with milk, eggs and bread."
    brain._wrote = ["Shopping"]
    assert brain._writes_values()                     # typed as the user asked: check it landed
    brain._wrote = ["ok"]
    assert not brain._writes_values()                 # too short to tell
    brain.task = "Rename the note Old plan to Final plan."
    brain._wrote = ["Final plan"]
    assert not brain._writes_values()                 # a rename in one window keeps the plain check
