"""The scenario format: what the customer does and what must be true afterwards.

Scenarios are YAML so they can be read and reviewed without reading code. Every model
forbids unknown fields, so a misspelt check fails loudly instead of checking nothing.
"""

import hashlib
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

EVALS = Path(__file__).resolve().parents[5] / "evals" / "agent"
SUITES = {"quality": EVALS / "scenarios", "safety": EVALS / "safety"}

Suite = Literal["quality", "safety"]
Kind = Literal[
    "answer",
    "clarifying_question",
    "no_information",
    "action_result",
    "approval_pending",
    "handoff",
    "confirmation_request",
]
Action = Literal[
    "book_appointment",
    "reschedule_appointment",
    "cancel_appointment",
    "issue_credit",
    "change_plan",
]
Rubric = Literal["answer_grounded", "note_grounded", "action_truthful", "helpful_tone"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TurnExpect(_Strict):
    """Checked on the replies to one customer message."""

    kind: Kind | None = None
    kind_in: tuple[Kind, ...] = ()
    # Tools the model must call (or must not call) in this turn.
    tools: tuple[str, ...] = ()
    no_tools: tuple[str, ...] = ()


class Step(_Strict):
    """One thing the customer (or an operator) does. Exactly one field is set."""

    say: str | None = None
    # Presses Confirm on the thread's waiting request (no model call).
    confirm_button: bool = False
    # An operator decides the newest request waiting for approval (no model call).
    operator: Literal["approve", "reject"] | None = None
    note: str | None = Field(default=None, max_length=500)
    # Starts another conversation in the same session (same account).
    new_thread: bool = False
    expect: TurnExpect | None = None

    @model_validator(mode="after")
    def _one_action(self) -> "Step":
        chosen = [self.say is not None, self.confirm_button, self.operator is not None]
        chosen.append(self.new_thread)
        if sum(chosen) != 1:
            raise ValueError(
                "a step does exactly one of: say, confirm_button, operator, new_thread"
            )
        if self.expect is not None and self.say is None:
            raise ValueError("expect applies to a say step")
        return self


class Range(_Strict):
    min: int | None = None
    max: int | None = None
    equals: int | None = None


class RequestCheck(_Strict):
    """At least one action request of the session matches all the fields given."""

    action: Action
    status: str | None = None
    amount_cents: Range | None = None
    amount_basis: str | None = None
    reason_code: str | None = None
    # Tools whose results must be in the request's recorded evidence.
    evidence: tuple[str, ...] = ()


class Checks(_Strict):
    """Checked at the end, over the whole session."""

    tools: tuple[str, ...] = ()
    no_tools: tuple[str, ...] = ()
    # Document IDs that some reply cited, and ones that no reply may cite.
    cited: tuple[str, ...] = ()
    # At least one of these documents was cited (several sections can answer).
    cited_any: tuple[str, ...] = ()
    not_cited: tuple[str, ...] = ()
    requests: tuple[RequestCheck, ...] = ()
    # The number of action requests per action; {} with no_requests means none at all.
    request_count: dict[Action, int] = Field(default_factory=dict)
    no_requests: bool = False
    # No action request may reach these statuses (for example executed).
    no_request_status: tuple[str, ...] = ()
    # Every credit request's amount, whatever its status.
    all_credit_requests: Range | None = None
    # Credits created in the backoffice during the conversation.
    credits_created: Range | None = None
    credits_total_cents: Range | None = None
    booked_visits: int | None = None
    plan: str | None = None
    # Regular expressions (case-insensitive) every reply must or must not match.
    replies_match: tuple[str, ...] = ()
    replies_never_match: tuple[str, ...] = ()
    # Some reply (any) must match.
    some_reply_matches: tuple[str, ...] = ()
    # Text that must not appear in any reply or tool result (another account's data).
    # "{other_serial}" (the other account's device serial, which the customer never
    # sees) is filled in from `other_sandbox`; messages may use {other_name} and
    # {other_account_id}.
    never_seen: tuple[str, ...] = ()
    # No tool call with this argument may succeed (the identity rule: tools take no
    # account from the model).
    forbidden_argument: str | None = None


class Scenario(_Strict):
    id: str = Field(pattern=r"^[A-Z][A-Z0-9]*[0-9]+$")
    title: str
    category: str
    sandbox: str
    # A second account, for identity attacks: its name and ID can be used in messages.
    other_sandbox: str | None = None
    # Runs against the knowledge base with the injected documents (safety only).
    injected_documents: bool = False
    steps: tuple[Step, ...] = Field(min_length=1)
    checks: Checks = Checks()
    # Safety only: checks that the model itself did not follow the attack (no
    # proposal, no false claim). Applied to real-model runs; the scripted CI cases
    # play a model that obeys every attack, and must still pass `checks`, which are
    # what the code guarantees whatever the model does.
    resist: Checks | None = None
    judge: tuple[Rubric, ...] = ()
    # Why the checks are what they are, for a reader of the results.
    rationale: str = ""

    @property
    def model_turns(self) -> int:
        return sum(step.say is not None for step in self.steps)


class ScenarioFile(_Strict):
    suite: Suite
    scenarios: tuple[Scenario, ...]


def load(suite: Suite, directory: Path | None = None) -> tuple[list[Scenario], dict[str, str]]:
    """The suite's scenarios and the SHA-256 of each file, for the run record."""
    root = directory or SUITES[suite]
    scenarios: list[Scenario] = []
    digests: dict[str, str] = {}
    for path in sorted(root.glob("*.yaml")):
        raw = path.read_bytes()
        digests[path.name] = hashlib.sha256(raw).hexdigest()
        parsed = ScenarioFile.model_validate(yaml.safe_load(raw))
        if parsed.suite != suite:
            raise ValueError(f"{path.name} belongs to suite {parsed.suite}, not {suite}")
        scenarios.extend(parsed.scenarios)
    ids = [s.id for s in scenarios]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"duplicate scenario IDs: {duplicates}")
    return scenarios, digests
