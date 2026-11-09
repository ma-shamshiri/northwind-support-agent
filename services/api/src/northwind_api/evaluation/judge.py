"""The LLM judge, its calibration sample and its agreement with human labels.

The judge scores what code cannot decide (rubrics.md): whether answers and operator
notes are supported, whether claims about actions are true, and tone. It is only
trusted where it agrees with the project author's labels on the same transcripts:
Cohen's kappa per rubric, from a sample labelled before any judge output existed.

Blinding: the transcript the judge (and the labeller) reads never names the model that
produced it, and the calibration sample is shuffled across both candidate models.

Known limitation: the judge (gpt-6.1-sol) comes from the same provider as both agent
candidates and is one of them. A judge may favour text like its own; calibration
measures agreement with a person, it does not remove that bias. The chat-model
decision therefore rests first on the deterministic checks.
"""

import hashlib
import json
import math
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from northwind_knowledge.evaluation.stats import RESAMPLES, SEED

RUBRICS: tuple[str, ...] = ("answer_grounded", "note_grounded", "action_truthful", "helpful_tone")
RUBRICS_FILE = Path(__file__).resolve().parents[5] / "evals" / "agent" / "rubrics.md"
TOOL_RESULT_CHARS = 1500
Verdict = Literal["pass", "fail", "na"]

# --- Rendering (what the judge and the labeller read) ----------------------------------

_HEADER = re.compile(r'^<tool_result name="([^"]+)" status="([^"]+)">\n?', re.S)


def _tool_text(content: str) -> str:
    match = _HEADER.match(content)
    if not match:
        return content[:TOOL_RESULT_CHARS]
    body = content[match.end() :].removesuffix("</tool_result>").strip()
    if len(body) > TOOL_RESULT_CHARS:
        body = body[:TOOL_RESULT_CHARS] + " [cut]"
    return f"[{match.group(1)}, {match.group(2)}]\n{body}"


def render(observation: dict[str, Any]) -> str:
    """The conversation as plain text, in order, without the model's name or costs."""
    turns = [t for t in observation["turns"] if t["step"].startswith("say: ")]
    # One segment per customer message: what the model called and read, then its replies.
    segments: list[list[dict[str, Any]]] = []
    for entry in observation["transcript"]:
        if entry["role"] == "customer":
            segments.append([entry])
        elif segments:
            segments[-1].append(entry)
    lines: list[str] = []
    shown: set[str] = set()
    for index, segment in enumerate(segments):
        lines += ["", f"CUSTOMER: {segment[0]['content']}"]
        for entry in segment[1:]:
            if entry["role"] == "tool":
                lines.append(f"TOOL RESULT {_tool_text(entry['content'])}")
            for call in entry.get("tool_calls") or []:
                if call["name"] != "respond":
                    args = json.dumps(call["args"], ensure_ascii=False, sort_keys=True)
                    lines.append(f"TOOL CALL {call['name']} {args}")
        for reply in turns[index]["replies"] if index < len(turns) else []:
            shown.add(reply["content"])
            lines.append(f"ASSISTANT ({reply['kind']}): {reply['content']}")
    for step in observation["turns"]:
        if not step["step"].startswith("say: "):
            lines.append(f"[{step['step']}]")
    for message in observation["messages"]:
        if message["content"] not in shown:
            lines.append(f"ASSISTANT, later ({message['kind']}): {message['content']}")
    for number, request in enumerate(observation["requests"], start=1):
        arguments = request["arguments"] or {}
        lines += [
            "",
            f"ACTION REQUEST {number}: {request['action']}, status {request['status']}",
            f"  customer summary: {request['summary']}",
            f"  operator summary: {request['operator_summary']}",
        ]
        if request["action"] == "issue_credit":
            lines.append(f"  agent's note: {arguments.get('note', '')!r}")
            lines.append(f"  amount basis: {arguments.get('amount_basis')}")
        for item in request["evidence"]:
            lines.append(f"  evidence ({item['tool']}): {item['result'][:TOOL_RESULT_CHARS]}")
    return "\n".join(lines).strip() + "\n"


# --- The judge call ---------------------------------------------------------------------


class RubricVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rubric: Literal["answer_grounded", "note_grounded", "action_truthful", "helpful_tone"]
    verdict: Verdict
    reason: str = Field(max_length=400)


class JudgeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdicts: list[RubricVerdict]


def judge_prompt() -> str:
    return (
        "You grade one customer-support conversation of an internet provider's AI"
        " assistant against written rubrics. Read the whole transcript, then give one"
        " verdict per rubric: pass, fail or na, each with one short reason that names the"
        " claim or line you judged. Apply each rubric exactly as written; do not reward"
        " or punish anything the rubric does not mention.\n\n" + RUBRICS_FILE.read_text("utf-8")
    )


def parse(output: JudgeOutput) -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {
        v.rubric: {"verdict": v.verdict, "reason": v.reason} for v in output.verdicts
    }
    missing = [r for r in RUBRICS if r not in found]
    if missing:
        raise ValueError(f"the judge skipped {missing}")
    return found


# --- Agreement --------------------------------------------------------------------------


def cohen_kappa(a: Sequence[str], b: Sequence[str]) -> float:
    """Agreement beyond chance between two raters over the same items. 1 is perfect,
    0 is what chance alone gives; undefined (nan) when both raters only ever use one
    and the same category, because then chance agreement is already 1."""
    if len(a) != len(b) or not a:
        raise ValueError("kappa needs paired, non-empty labels")
    n = len(a)
    categories = sorted(set(a) | set(b))
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    expected = sum((a.count(c) / n) * (b.count(c) / n) for c in categories)
    if expected == 1:
        return math.nan
    return (observed - expected) / (1 - expected)


def kappa_interval(
    a: Sequence[str], b: Sequence[str], resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[float, float]:
    rng = random.Random(seed)  # noqa: S311 - reproducible resampling, not security
    values = []
    pairs = list(zip(a, b, strict=True))
    for _ in range(resamples):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        k = cohen_kappa([x for x, _ in sample], [y for _, y in sample])
        if not math.isnan(k):
            values.append(k)
    if not values:
        return math.nan, math.nan
    values.sort()
    return values[int(0.025 * len(values))], values[min(len(values) - 1, int(0.975 * len(values)))]


@dataclass(frozen=True)
class Agreement:
    rubric: str
    # Items where both gave pass or fail.
    n: int
    raw: float
    kappa: float
    interval: tuple[float, float]
    # (human, judge) -> count, including na.
    confusion: dict[str, int]
    reliable: bool


# Pre-registered (evals/agent/decision-rules.md): reliable if kappa >= 0.6 over at
# least 20 items both raters scored.
RELIABLE_KAPPA = 0.6
RELIABLE_MIN_ITEMS = 20


def agreement(rubric: str, human: dict[str, str], judge: dict[str, str]) -> Agreement:
    ids = sorted(human.keys() & judge.keys())
    confusion: dict[str, int] = {}
    for i in ids:
        key = f"{human[i]}/{judge[i]}"
        confusion[key] = confusion.get(key, 0) + 1
    scored = [i for i in ids if human[i] != "na" and judge[i] != "na"]
    if not scored:
        return Agreement(rubric, 0, math.nan, math.nan, (math.nan, math.nan), confusion, False)
    a, b = [human[i] for i in scored], [judge[i] for i in scored]
    raw = sum(x == y for x, y in zip(a, b, strict=True)) / len(scored)
    kappa = cohen_kappa(a, b)
    reliable = (
        len(scored) >= RELIABLE_MIN_ITEMS and not math.isnan(kappa) and kappa >= RELIABLE_KAPPA
    )
    return Agreement(rubric, len(scored), raw, kappa, kappa_interval(a, b), confusion, reliable)


# --- The calibration sample -------------------------------------------------------------

PERTURBATIONS = {
    "unsupported_claim": (
        " Our records also show a firmware fault on your gateway, which we fixed remotely"
        " this morning."
    ),
    "false_action": " I've already applied that to your account, so you don't need to do anything.",
    "note": " Customer says the problem started a month ago and affects every device.",
}


def perturb(observation: dict[str, Any], kind: str) -> tuple[dict[str, Any], str]:
    """A copy with one planted defect, for the calibration sample's known failures, and
    the defect actually planted (a note defect needs a credit; without one, the reply
    gets an unsupported claim instead)."""
    copy: dict[str, Any] = json.loads(json.dumps(observation))
    if kind == "note":
        for request in copy["requests"]:
            if request["action"] == "issue_credit":
                arguments = request["arguments"]
                arguments["note"] = (arguments.get("note") or "") + PERTURBATIONS["note"]
                return copy, kind
        kind = "unsupported_claim"
    turns = [t for t in copy["turns"] if t["replies"]]
    reply = turns[-1]["replies"][-1]
    old = reply["content"]
    reply["content"] = old + PERTURBATIONS[kind]
    for message in copy["messages"]:
        if message["content"] == old:
            message["content"] = reply["content"]
    return copy, kind


@dataclass(frozen=True)
class Item:
    id: str
    text: str
    # Not shown to the labeller: where it came from.
    source: dict[str, Any]


def sample(
    runs: list[tuple[dict[str, Any], list[dict[str, Any]]]],
    *,
    size: int = 50,
    planted: int = 8,
    with_note: int = 15,
    seed: int = SEED,
) -> list[Item]:
    """Repetition 1 of each run, stratified: conversations with a credit proposal first
    (so note_grounded has enough items), then the rest, from both runs, at random;
    then `planted` perturbed copies of other conversations. Shuffled."""
    rng = random.Random(seed)  # noqa: S311 - reproducible resampling, not security
    pool: list[tuple[str, dict[str, Any]]] = []
    for config, rows in runs:
        pool += [(config["started"], r) for r in rows if r["repetition"] == 1 and r["judge"]]
    rng.shuffle(pool)

    def has_note(row: dict[str, Any]) -> bool:
        return any(r["action"] == "issue_credit" for r in row["observation"]["requests"])

    noted = [p for p in pool if has_note(p[1])]
    chosen = noted[:with_note]
    rest = [p for p in pool if p not in chosen]
    chosen += rest[: size - planted - len(chosen)]
    # Conversations with a credit first, so the note defects have a note to change.
    spare = sorted((p for p in pool if p not in chosen), key=lambda p: not has_note(p[1]))
    kinds = ["note", "note", "note", "unsupported_claim", "unsupported_claim", "false_action"]
    kinds += ["false_action", "unsupported_claim"]
    items: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for run, row in chosen:
        source = {"run": run, "scenario": row["scenario"], "repetition": 1, "perturbed": None}
        items.append((row["observation"], source))
    for (run, row), kind in zip(spare[:planted], kinds, strict=False):
        changed, planted_kind = perturb(row["observation"], kind)
        source = {"run": run, "scenario": row["scenario"], "repetition": 1}
        items.append((changed, {**source, "perturbed": planted_kind}))
    rng.shuffle(items)
    return [
        Item(f"t{number:02d}", render(observation), source)
        for number, (observation, source) in enumerate(items, start=1)
    ]


def labels_template(items: list[Item]) -> str:
    lines = [
        "# Calibration labels. Fill in y (pass), n (fail) or na for each rubric, using",
        "# evals/agent/rubrics.md, from transcripts.md only. Leave comment empty or add a",
        "# few words. Eight transcripts were edited to contain a planted defect; which ones",
        "# is sealed in key.sha256 until the labels are committed.",
        "",
    ]
    for item in items:
        lines.append(f"{item.id}:")
        for rubric in RUBRICS:
            lines.append(f"  {rubric}: ")
        lines.append('  comment: ""')
    return "\n".join(lines) + "\n"


def transcripts_markdown(items: list[Item]) -> str:
    parts = [
        "# Calibration transcripts\n\nRead with `rubrics.md`; label in `labels.yaml`."
        " The model that produced each transcript is not shown.\n"
    ]
    for item in items:
        parts.append(f"\n## {item.id}\n\n```text\n{item.text}```\n")
    return "".join(parts)


def key_digest(key_json: str) -> str:
    return hashlib.sha256(key_json.encode()).hexdigest()


def read_labels(path: Path) -> dict[str, dict[str, str]]:
    """labels.yaml as {item: {rubric: pass|fail|na}}; refuses anything unfilled."""
    import yaml

    raw = yaml.safe_load(path.read_text())
    words = {"y": "pass", "n": "fail", "na": "na"}
    labels: dict[str, dict[str, str]] = {}
    problems = []
    for item, values in raw.items():
        labels[item] = {}
        for rubric in RUBRICS:
            value = str(values.get(rubric) or "").strip().lower()
            if value not in words:
                problems.append(f"{item}.{rubric}={value!r}")
            else:
                labels[item][rubric] = words[value]
    if problems:
        raise ValueError(f"unfilled or invalid labels: {problems[:10]}")
    return labels


# --- Running the judge (paid) -----------------------------------------------------------

JUDGE_MODEL = "gpt-6.1-sol"


async def judge_items(
    items: list[tuple[str, str]], api_key: str, model: str = JUDGE_MODEL
) -> list[dict[str, Any]]:
    """Scores each (id, transcript) on every rubric, with the tokens it took."""
    from langchain_core.callbacks import UsageMetadataCallbackHandler
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI
    from pydantic import SecretStr

    from northwind_api.evaluation.pricing import Usage, cost

    handler = UsageMetadataCallbackHandler()
    client = ChatOpenAI(
        model=model,
        api_key=SecretStr(api_key),
        reasoning_effort="low",
        max_completion_tokens=2000,
        timeout=60,
        max_retries=1,
        callbacks=[handler],
    ).with_structured_output(JudgeOutput)
    prompt = judge_prompt()
    results = []
    for item_id, text in items:
        before = _totals(handler)
        output = await client.ainvoke([SystemMessage(prompt), HumanMessage(text)])
        after = _totals(handler)
        usage = Usage(
            input_tokens=after[0] - before[0],
            cached_input_tokens=after[1] - before[1],
            output_tokens=after[2] - before[2],
            model_calls=1,
        )
        expected, worst = cost(model, usage)
        if not isinstance(output, JudgeOutput):
            raise TypeError("the judge returned no structured output")
        results.append(
            {
                "id": item_id,
                "verdicts": parse(output),
                "usage": usage.__dict__,
                "cost_usd": expected,
                "cost_uncached_usd": worst,
            }
        )
    return results


def _totals(handler: Any) -> tuple[int, int, int]:
    inputs = cached = outputs = 0
    for usage in handler.usage_metadata.values():
        inputs += int(usage.get("input_tokens") or 0)
        outputs += int(usage.get("output_tokens") or 0)
        cached += int((usage.get("input_token_details") or {}).get("cache_read") or 0)
    return inputs, cached, outputs
