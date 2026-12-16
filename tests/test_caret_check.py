"""Typing right after a click goes out only if the click gave a text field the keyboard
(measured on the practice mail: a click on To moved the Win32 caret into To; a click 70 px
above it left the caret in the old field, and the address was typed into the wrong place)."""
import asyncio
from types import SimpleNamespace

from freefall.brain.loop import Brain


def check(before, afters, click_y=845.0):
    seq = list(afters)

    def caret():
        return seq.pop(0) if len(seq) > 1 else seq[0]

    me = SimpleNamespace(caret_at=caret, _caret_probe=(558.0, click_y, before, 37.5))
    me._caret_now = lambda: Brain._caret_now(me)
    timing = SimpleNamespace(extra={})
    return asyncio.run(Brain._caret_check(me, timing)), timing.extra["caret"]


def test_a_caret_that_stayed_in_another_field_stops_the_typing():
    why, log = check((162, 880), [(162, 880)], click_y=727.0)     # clicked the inbox, caret still in Subject
    assert "nothing at that point took the keyboard" in why and log["blocked"] and log["moved"] is False


def test_a_caret_that_moved_lets_the_typing_go():
    assert check((162, 880), [(162, 880), (162, 830)])[0] == ""   # moved a moment later: waited for it


def test_a_caret_that_moved_anywhere_counts_as_taken():
    assert check((162, 880), [(400, 300)])[0] == ""               # e.g. a button that opened a search box


def test_no_caret_information_never_blocks():
    assert check(None, [None])[0] == ""
    assert check(None, [(162, 880)])[0] == ""
    assert check((162, 880), [None])[0] == ""
    me = SimpleNamespace(caret_at=lambda: 1 / 0)
    assert Brain._caret_now(me) is None                            # a failing reader is "unknown"


def test_clicking_the_field_that_already_has_the_caret_is_fine():
    assert check((162, 830), [(162, 830)], click_y=845.0)[0] == ""
