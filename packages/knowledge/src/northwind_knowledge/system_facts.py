"""Reads the current system facts from the backoffice and agent core.

A development-time tool for the consistency check (`northwind-knowledge validate`
and the knowledge tests). The backoffice and agent core are imported inside the
function and are not dependencies of this package: in this workspace they are
always installed, while a deployed component that only retrieves never calls this.

Limits come from the backoffice settings defaults, which are the documented
policy; a deployment could override them through BACKOFFICE_* variables, and the
knowledge base describes the defaults.
"""

import re
from datetime import UTC, datetime
from typing import Any

from northwind_knowledge.facts import SerialFormat, SystemFacts, SystemPlan

_MODEL = re.compile(r"\bNW-[A-Za-z0-9]+\b")


def load_system_facts() -> SystemFacts:
    from agent_core.policy import CREDIT_APPROVAL_THRESHOLD_CENTS
    from northwind_backoffice import scenarios
    from northwind_backoffice.catalogue import PLAN_CATALOGUE
    from northwind_backoffice.config import Settings
    from northwind_backoffice.models import InvoiceLineKind

    def default(field: str) -> Any:
        return Settings.model_fields[field].default

    prices = {plan.id: plan.monthly_price_cents for plan in PLAN_CATALOGUE}
    # The installation fee and the invoice terms live in the scenario builder, so
    # they are read from a built sandbox rather than copied here.
    billing = scenarios.build(scenarios.Scenario.BILLING_QUESTION, datetime.now(UTC), prices)
    latest = billing.invoices[0]
    installation = next(
        line.amount_cents
        for line in latest.lines
        if line.kind is InvoiceLineKind.ONE_OFF and line.description == "Professional installation"
    )
    models = tuple(sorted(set(_MODEL.findall(scenarios.MODEM_MODEL))))

    return SystemFacts(
        plans=tuple(
            SystemPlan(p.id, p.name, p.download_mbps, p.upload_mbps, p.monthly_price_cents)
            for p in PLAN_CATALOGUE
        ),
        credit_approval_threshold_cents=CREDIT_APPROVAL_THRESHOLD_CENTS,
        max_single_credit_cents=int(default("max_single_credit_cents")),
        max_credit_cents_per_30_days=int(default("max_credit_cents_per_30_days")),
        plan_change_cooldown_days=int(default("plan_change_cooldown_days")),
        min_booking_lead_minutes=int(default("min_booking_lead_minutes")),
        booking_horizon_days=scenarios.SLOT_DAYS,
        appointment_windows=tuple(scenarios.SLOT_WINDOWS),
        professional_installation_cents=installation,
        invoice_due_days=(latest.due_on - latest.issued_on).days,
        sandbox_device_models=models,
        sandbox_serial_formats=tuple(
            SerialFormat(model, scenarios.SERIAL_PREFIX, scenarios.SERIAL_DIGITS)
            for model in models
        ),
    )
