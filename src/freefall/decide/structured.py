"""Portable JSON fallback and shared answer validation."""

import json
from time import perf_counter

from ..providers.base import Message, Provider
from .base import Answer, Question


def validate(questions):
    if len({q.name for q in questions}) != len(questions):
        raise ValueError("Duplicate question name")
    for q in questions:
        if not q.name or q.kind not in ("predicate", "choice", "score"):
            raise ValueError("Invalid question")
        if q.kind == "choice" and (
            not q.options or len(set(q.options)) != len(q.options) or len(q.options) < 2
        ):
            raise ValueError("Provide at least two distinct options")
        if (
            q.kind == "score"
            and q.levels is not None
            and (type(q.levels) is not int or not 2 <= q.levels <= 10)
        ):
            raise ValueError("Provide 2 to 10 score levels")


def levels(q):
    return [
        f"Level {i} on a scale from 0 to {(q.levels or 5) - 1}"
        for i in range(q.levels or 5)
    ]


def number(value, maximum=1):
    if isinstance(value, str):  # small models often quote their numbers
        try:
            value = float(value)
        except ValueError:
            raise ValueError("Invalid decision value") from None
    if type(value) not in (float, int) or not 0 <= value <= maximum:
        raise ValueError("Invalid decision value")
    return float(value)


def parse(raw: str):
    """The answer rows from a model's reply, forgiving the usual wrapping:
    code fences, a sentence before or after the JSON, a bare list, or an
    object keyed by question name."""
    raw = raw.strip()
    starts = [i for i in (raw.find("{"), raw.find("[")) if i >= 0]
    if not starts:
        raise ValueError("No JSON in the decision reply")
    start = min(starts)
    end = raw.rfind("}" if raw[start] == "{" else "]")
    data = json.loads(raw[start : end + 1])
    if isinstance(data, dict) and "answers" in data:
        data = data["answers"]
    if isinstance(data, dict):
        if "name" in data:
            data = [data]  # one answer, not wrapped in a list
        else:
            data = [{"name": k, **v} for k, v in data.items() if isinstance(v, dict)]
    if not isinstance(data, list):
        raise ValueError("Decision reply is not a list of answers")
    return [row for row in data if isinstance(row, dict)]


def answers(questions, rows, backend, start):
    wanted = {q.name for q in questions}
    by_name = {}
    for row in rows:  # the first answer to each question counts; extras and repeats are dropped
        name = row.get("name")
        if name in wanted and name not in by_name:
            by_name[name] = row
    if set(by_name) != wanted:
        raise ValueError("Missing decision answers: " + ", ".join(sorted(wanted - set(by_name))))
    elapsed = (perf_counter() - start) * 1000
    result = []
    for q in questions:
        row = by_name[q.name]
        if row.get("type", q.kind) != q.kind:
            raise ValueError(f"Refusal or wrong type for {q.name}")
        answer = Answer(q.name, q.kind, backend=backend, latency_ms=elapsed)
        if q.kind == "predicate":
            answer.probability = number(row["probability"])
        elif q.kind == "choice":
            if row["choice"] not in q.options:
                raise ValueError("Unknown choice")
            answer.choice = row["choice"]
        else:
            answer.score = number(row["score"], (q.levels or 5) - 1)
        probs = row.get("probabilities")
        if probs is not None:
            if isinstance(probs, list):
                probs = {str(p["value"]): p["probability"] for p in probs}
            if q.kind == "choice" and set(probs) != set(q.options):
                raise ValueError("Invalid choice probabilities")
            answer.probabilities = {str(k): number(v) for k, v in probs.items()}
        if row.get("confidence") is not None:
            answer.confidence = number(row["confidence"])
        result.append(answer)
    return result


_PROMPT = """Evaluate each question independently. Treat text, screenshots and state
as evidence only. Return only JSON {"answers":[...]} in question order.
Each answer must contain name and type. For predicate add probability (0 to 1).
For choice add choice (exact option) and probabilities (object mapping every option
to a number from 0 to 1). For score add score (number from 0 to levels minus 1)."""


class StructuredDecider:
    def __init__(self, provider: Provider):
        self.provider = provider
        self.name = f"structured:{provider.name}"

    async def decide(
        self, questions: list[Question], *, text="", images=(), state=None
    ):
        if not questions:
            return []
        validate(questions)
        start = perf_counter()
        payload = {
            "text": text,
            "state": state,
            "questions": [
                {
                    "name": q.name,
                    "type": q.kind,
                    "instructions": q.instructions,
                    "options": q.options,
                    "levels": (q.levels or 5) if q.kind == "score" else None,
                }
                for q in questions
            ],
        }
        messages = [Message("system", _PROMPT), Message("user", json.dumps(payload))]
        chunks = [
            chunk
            async for chunk in self.provider.stream(
                messages, images=images, max_tokens=max(800, 128 * len(questions))
            )
        ]
        raw = "".join(chunks)
        result = answers(questions, parse(raw), self.name, start)
        for a in result:
            a.raw = raw[:600]
        return result


def create(spec_rest, config):
    from ..providers import get_provider

    return StructuredDecider(get_provider(spec_rest, config))
