from freefall.commands import Rejected, parse_line


def p(line):
    return parse_line(line, width=1280, height=720)


def test_a_bare_click_count_of_1_or_2_is_read():
    assert p("click 148 591 left 1").args["count"] == 1
    assert p("click 148 591 left 2").args["count"] == 2
    assert p("click 148 591 2").args == {"x": 148, "y": 591, "button": "left", "count": 2}
    assert p("click 148 591 right 1").args["button"] == "right"


def test_other_counts_are_still_refused():
    for line in ("click 148 591 left 3", "click 148 591 left 0", "click 148 591 left 10", "click 148 591 left 1.5"):
        assert isinstance(p(line), Rejected), line
    assert p("click 148 591 left x3").args["count"] == 3          # the written form still works
