"""Decider contract: bounded, typed judgments answered by a fast backend.

Backends: OpenAI Decisions API (`openai:<model>`), structured output on any
provider (`structured:<provider spec>`), TypeSafe Jev (`jev:...`), and the
offline `local` heuristic decider in `decide/local.py`.

Adapter convention: each backend module exposes
`create(spec_rest: str, config) -> Decider`, where `spec_rest` is the decider
string after the first colon (for "structured:openrouter:x/y" it is
"openrouter:x/y").
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, Sequence, runtime_checkable

from ..types import Frame

__all__ = [
    "Question",
    "Answer",
    "Decider",
    "Frame",
    "addressed_to_agent",
    "target",
    "step_done",
    "risk",
    "needs_replan",
]


@dataclass
class Question:
    name: str
    kind: Literal["predicate", "choice", "score"]
    instructions: str
    options: list[str] | None = None  # for choice
    levels: int | None = None  # for score (2-10)


@dataclass
class Answer:
    name: str
    kind: str
    probability: float | None = None  # predicate
    choice: str | None = None  # choice
    probabilities: dict[str, float] | None = None
    score: float | None = None  # score (0 .. levels-1; may be fractional)
    latency_ms: float = 0.0
    backend: str = ""
    confidence: float | None = None  # choice confidence when the backend reports it (Decisions API)
    raw: str = ""  # the model's reply as received (for the run log; first 600 characters)


@runtime_checkable
class Decider(Protocol):
    name: str

    async def decide(
        self,
        questions: list[Question],
        *,
        text: str = "",
        images: Sequence[Frame] = (),
        state: dict | None = None,
    ) -> list[Answer]: ...


# The five standard questions. Builders keep wording in one place
# so every backend sees identical instructions.


def addressed_to_agent() -> Question:
    return Question(
        name="addressed_to_agent",
        kind="predicate",
        instructions=(
            "Is this transcript chunk a request or instruction addressed to the computer "
            "assistant (as opposed to background talk, a phone call, or the user talking "
            "to someone else)?"
        ),
    )


def target(options: list[str]) -> Question:
    return Question(
        name="target",
        kind="choice",
        instructions=(
            "The user referred to something on screen (for example 'this' or 'that'). "
            "Which candidate element do they most likely mean?"
        ),
        options=options,
    )


def step_done() -> Question:
    return Question(
        name="step_done",
        kind="predicate",
        instructions=(
            "Looking at the latest screenshot, has the expected effect described in the "
            "text happened?"
        ),
    )


def risk(levels: int = 5) -> Question:
    return Question(
        name="risk",
        kind="score",
        instructions=(
            "How risky is executing this ONE computer action right now? Judge only this action, "
            "not the task as a whole: a task that ends in sending or deleting is made of many "
            "harmless steps. Low = reversible, harmless: moving, scrolling, opening, clicking "
            "into a text field, selecting a row or an option, typing or editing a draft, a "
            "form or a cell (the draft can still be changed before it goes out). High = this "
            "action itself is the one that cannot be taken back: clicking a button such as "
            "Send, Submit, Delete, Pay, Buy, Post or Confirm, pressing Enter where that sends "
            "or submits, deleting files or data, changing security settings, running shell "
            "commands that modify the system."
        ),
        levels=levels,
    )


def commits() -> Question:
    """A reading question, not a judgement: what is under the click?"""
    return Question(
        name="commits",
        kind="predicate",
        instructions=(
            "Look at the red ring in the picture: it marks exactly where the click will land. Is the "
            "thing inside the ring a button or link whose own label means it sends, submits, deletes, "
            "removes, pays, buys, orders, posts, publishes, transfers or confirms something (for "
            "example Send, Submit, Delete, Remove, Pay, Buy, Post, Confirm)? Answer about that label "
            "only. A text field, a list row, a tab, a menu title or empty space is a no."
        ),
    )


def needs_replan() -> Question:
    return Question(
        name="needs_replan",
        kind="predicate",
        instructions=(
            "Given the latest screenshot and the plan in the text, is the plan stale "
            "(the screen changed in a way that makes the remaining steps wrong, e.g. a "
            "dialog, error, login wall or a different app appeared)?"
        ),
    )
