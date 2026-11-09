"""Consistency of the knowledge base with the systems it describes.

Support documents restate facts the backoffice and the agent policy enforce: plan
prices and speeds, credit limits, booking rules, the installed modem model. If a
document drifts from the system, the agent would cite a wrong price with a
confident citation. These checks make that drift fail the build.

Each document declares in front matter (`facts:`) which system facts it states. The
rules, for current documents:

1. Every declared fact must exist, and its value must appear in the body.
2. Every dollar amount in the body must be the value of a declared fact or be
   listed in `other_amounts` (example figures that are not system facts).
3. A line naming exactly one plan must not show another plan's price without its
   own, and a table row naming exactly one plan must show that plan's price.

For all documents, current or superseded: every `NW-` model must be a known device,
`applies_to` may only name known devices or plan IDs, and every serial number prefix
(`NWG5`, `NWG5E`) must be followed on the same line by its digit count ("seven
digits"). The NW-G5 prefix is also the start of the NW-G5e prefix, so a prefix alone
does not tell the models apart; the digit count does. Across the knowledge base,
every plan's price and every sandbox device must be documented somewhere current.

Superseded documents are exempt from rules 1-3: they keep their old values on
purpose, as a record of what used to apply.

The values themselves (`SystemFacts`) come from the backoffice and agent core
through `system_facts.py`; this module imports neither, so the package never
depends on the backoffice at runtime.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import time

from northwind_knowledge.documents import Document, Status

# Devices described only in the knowledge base: customers still have them, but the
# backoffice sandboxes only install the NW-G5. The sandbox models come from
# SystemFacts.
KNOWLEDGE_ONLY_DEVICES = frozenset({"NW-G5e", "NW-ONT2", "NW-M2"})

_AMOUNT = re.compile(r"\$(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?")
_DEVICE = re.compile(r"\bNW-[A-Za-z0-9]+\b")
_DIGIT_COUNT = re.compile(r"\b(\w+) digits\b")
_NUMBER_WORDS = {4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


@dataclass(frozen=True)
class SystemPlan:
    id: str
    name: str
    download_mbps: int
    upload_mbps: int
    monthly_price_cents: int


@dataclass(frozen=True)
class SerialFormat:
    model: str
    prefix: str
    digits: int


# Serial number formats of devices known only to the knowledge base; the sandbox
# device's format comes from SystemFacts.
KNOWLEDGE_ONLY_SERIALS = (SerialFormat("NW-G5e", "NWG5E", 6),)


@dataclass(frozen=True)
class SystemFacts:
    plans: tuple[SystemPlan, ...]
    credit_approval_threshold_cents: int
    max_single_credit_cents: int
    max_credit_cents_per_30_days: int
    plan_change_cooldown_days: int
    min_booking_lead_minutes: int
    booking_horizon_days: int
    appointment_windows: tuple[tuple[time, time], ...]
    professional_installation_cents: int
    invoice_due_days: int
    sandbox_device_models: tuple[str, ...]
    sandbox_serial_formats: tuple[SerialFormat, ...]


@dataclass(frozen=True)
class Fact:
    """A system fact as it must appear in text.

    `required` holds groups of alternative spellings: every group must have at least
    one of its spellings in the body. Money facts also carry `cents`, which rule 2
    uses to accept the amount.
    """

    name: str
    required: tuple[tuple[str, ...], ...]
    cents: int | None = None


def money(cents: int) -> tuple[str, ...]:
    """Accepted spellings of an amount: `$45` and `$45.00`, or `$4.50`."""
    dollars, rest = divmod(cents, 100)
    exact = f"${dollars:,}.{rest:02d}"
    return (f"${dollars:,}", exact) if rest == 0 else (exact,)


def parse_amounts(text: str) -> list[int]:
    """Every dollar amount in `text`, in cents."""
    return [
        int(match.group(1).replace(",", "")) * 100 + int(match.group(2) or 0)
        for match in _AMOUNT.finditer(text)
    ]


def _days(days: int) -> tuple[str, ...]:
    return ("1 day",) if days == 1 else (f"{days} days",)


def _duration(minutes: int) -> tuple[str, ...]:
    if minutes % 60:
        return (f"{minutes} minutes",)
    hours = minutes // 60
    return ("1 hour",) if hours == 1 else (f"{hours} hours",)


def _window(start: time, end: time) -> tuple[str, ...]:
    padded = f"{start:%H:%M}-{end:%H:%M}"
    return (padded, padded.lstrip("0"))


def _money_fact(name: str, cents: int) -> Fact:
    return Fact(name, (money(cents),), cents)


def registry(system: SystemFacts) -> dict[str, Fact]:
    """Every fact a document can declare, by name."""
    facts: list[Fact] = []
    for plan in system.plans:
        if plan.download_mbps != plan.upload_mbps:
            # Every plan is symmetric today; an asymmetric one needs its own fact form.
            raise ValueError(f"plan {plan.id} is not symmetric")
        speed = plan.download_mbps
        facts += [
            Fact(f"plan.{plan.id}.name", ((plan.name,),)),
            Fact(f"plan.{plan.id}.speed", ((f"{speed:,} Mbps", f"{speed} Mbps"),)),
            _money_fact(f"plan.{plan.id}.price", plan.monthly_price_cents),
        ]
    facts += [
        _money_fact("credit.approval_threshold", system.credit_approval_threshold_cents),
        _money_fact("credit.max_single", system.max_single_credit_cents),
        _money_fact("credit.max_30_days", system.max_credit_cents_per_30_days),
        Fact("plan_change.cooldown", (_days(system.plan_change_cooldown_days),)),
        Fact("appointment.min_lead", (_duration(system.min_booking_lead_minutes),)),
        Fact("appointment.horizon", (_days(system.booking_horizon_days),)),
        Fact(
            "appointment.windows",
            tuple(_window(start, end) for start, end in system.appointment_windows),
        ),
        _money_fact("installation.professional", system.professional_installation_cents),
        Fact("invoice.due_days", (_days(system.invoice_due_days),)),
    ]
    facts += [Fact(f"device.{model}", ((model,),)) for model in system.sandbox_device_models]
    return {fact.name: fact for fact in facts}


def check_documents(documents: Iterable[Document], system: SystemFacts) -> list[str]:
    """Every consistency problem found, as `file: message` strings."""
    docs = list(documents)
    facts = registry(system)
    devices = KNOWLEDGE_ONLY_DEVICES | set(system.sandbox_device_models)
    plan_ids = {plan.id for plan in system.plans}
    problems: list[str] = []
    serials = system.sandbox_serial_formats + KNOWLEDGE_ONLY_SERIALS
    for document in docs:
        errors = _device_problems(document, devices, plan_ids)
        errors += _serial_problems(document, serials)
        if document.status is Status.CURRENT:
            errors += _fact_problems(document, facts)
            errors += _plan_line_problems(document, system.plans)
        problems += [f"{document.path.name}: {error}" for error in errors]

    current = [d for d in docs if d.status is Status.CURRENT]
    declared = {name for d in current for name in d.facts}
    for plan in system.plans:
        if f"plan.{plan.id}.price" not in declared:
            problems.append(f"no current document states the price of {plan.id}")
    covered = {item for d in current for item in d.applies_to}
    for model in system.sandbox_device_models:
        if model not in covered:
            problems.append(f"no current document applies to the sandbox device {model}")
    return problems


def _device_problems(document: Document, devices: frozenset[str], plan_ids: set[str]) -> list[str]:
    errors = [
        f"unknown device {name!r} (known: {', '.join(sorted(devices))})"
        for name in sorted(set(_DEVICE.findall(document.body)) - devices)
    ]
    errors += [
        f"applies_to names {item!r}, which is neither a known device nor a plan ID"
        for item in document.applies_to
        if item not in devices and item not in plan_ids
    ]
    return errors


def _serial_problems(document: Document, formats: tuple[SerialFormat, ...]) -> list[str]:
    digits = {f.prefix: f.digits for f in formats}
    # Longest first, so `NWG5E` is never read as `NWG5` followed by "E".
    prefix = re.compile(
        r"\b(" + "|".join(sorted(map(re.escape, digits), key=len, reverse=True)) + r")\b"
    )
    errors: list[str] = []
    lines = document.body.splitlines()
    for number, line in enumerate(lines, start=document.body_offset + 1):
        for match in prefix.finditer(line):
            expected = digits[match.group(1)]
            count = _DIGIT_COUNT.search(line, match.end())
            if count is None or _count_value(count.group(1)) != expected:
                errors.append(
                    f"line {number}: serial prefix {match.group(1)} must be followed by"
                    f" '{_NUMBER_WORDS[expected]} digits'"
                )
    return errors


def _count_value(word: str) -> int | None:
    if word.isdigit():
        return int(word)
    return next((n for n, w in _NUMBER_WORDS.items() if w == word.lower()), None)


def _fact_problems(document: Document, facts: Mapping[str, Fact]) -> list[str]:
    errors: list[str] = []
    allowed: set[int] = set()
    for name in document.facts:
        fact = facts.get(name)
        if fact is None:
            errors.append(f"declares unknown fact {name!r}")
            continue
        if fact.cents is not None:
            allowed.add(fact.cents)
        for group in fact.required:
            if not any(spelling in document.body for spelling in group):
                errors.append(f"declares {name} but the body never says {group[0]!r}")
    for extra in document.other_amounts:
        amounts = parse_amounts(extra)
        if len(amounts) != 1 or _AMOUNT.fullmatch(extra) is None:
            errors.append(f"other_amounts entry {extra!r} must be one amount such as '$4.50'")
        allowed.update(amounts)
    for number, line in enumerate(document.body.splitlines(), start=document.body_offset + 1):
        for cents in parse_amounts(line):
            if cents not in allowed:
                errors.append(
                    f"line {number}: {money(cents)[0]} is neither a declared fact"
                    " nor listed in other_amounts"
                )
    return errors


def _plan_line_problems(document: Document, plans: tuple[SystemPlan, ...]) -> list[str]:
    errors: list[str] = []
    patterns = {
        plan.id: re.compile(rf"(?<![\w-])(?:{re.escape(plan.name)}|{re.escape(plan.id)})(?![\w-])")
        for plan in plans
    }
    price = {plan.id: plan.monthly_price_cents for plan in plans}
    for number, line in enumerate(document.body.splitlines(), start=document.body_offset + 1):
        named = [plan_id for plan_id, pattern in patterns.items() if pattern.search(line)]
        amounts = set(parse_amounts(line))
        if len(named) != 1 or not amounts:
            continue
        plan_id = named[0]
        own = price[plan_id] in amounts
        others = {cents for other, cents in price.items() if other != plan_id} & amounts
        if others and not own:
            errors.append(
                f"line {number}: {plan_id} is shown with another plan's price"
                f" ({money(min(others))[0]}); its price is {money(price[plan_id])[0]}"
            )
        elif line.lstrip().startswith("|") and not own:
            errors.append(
                f"line {number}: table row for {plan_id} does not show its price"
                f" {money(price[plan_id])[0]}"
            )
    return errors
