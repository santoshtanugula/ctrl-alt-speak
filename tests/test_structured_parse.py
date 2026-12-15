"""The yes/no helper model's replies come wrapped in many ways; a usable answer must not be thrown away."""
from time import perf_counter

import pytest

from freefall.decide.base import Question
from freefall.decide.structured import answers, parse

QS = [Question("step_done", "predicate", "is it done"), Question("risk", "predicate", "is it risky")]


def read(raw):
    return {a.name: a.probability for a in answers(QS, parse(raw), "t", perf_counter())}


def test_plain_fenced_and_chatty_replies_all_read_the_same():
    plain = '{"answers":[{"name":"step_done","type":"predicate","probability":0.9},{"name":"risk","type":"predicate","probability":0.1}]}'
    want = {"step_done": 0.9, "risk": 0.1}
    assert read(plain) == want
    assert read("```json\n" + plain + "\n```") == want
    assert read("Here is my evaluation:\n```json\n" + plain + "\n```\nLet me know.") == want
    assert read(plain[len('{"answers":') : -1]) == want  # a bare list


def test_repeats_extras_quoted_numbers_and_name_keyed_objects():
    assert read('{"answers":[{"name":"step_done","probability":"0.8"},{"name":"step_done","probability":0.2},'
                '{"name":"other","probability":1},{"name":"risk","probability":0}]}') == {"step_done": 0.8, "risk": 0.0}
    assert read('{"step_done":{"probability":1},"risk":{"probability":0.3}}') == {"step_done": 1.0, "risk": 0.3}


def test_a_missing_answer_is_named_and_nonsense_is_refused():
    with pytest.raises(ValueError, match="risk"):
        read('{"answers":[{"name":"step_done","probability":0.9}]}')
    with pytest.raises(ValueError):
        read("I cannot help with that.")
    with pytest.raises(ValueError):
        read('{"answers":[{"name":"step_done","probability":7},{"name":"risk","probability":0}]}')
