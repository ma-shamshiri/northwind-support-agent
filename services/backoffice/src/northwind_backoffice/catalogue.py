"""The plan catalogue as code, for anything that must agree with it.

Migration 0001 seeds the `plans` table from its own copy of these values, because a
migration is frozen history and must not change when application code does. A
migration test checks that the seeded rows equal this constant, so the two copies
cannot drift. The knowledge base consistency check (packages/knowledge) compares
documents against this constant too.

Changing a plan means a new migration and an update here, in the same change.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PlanSpec:
    id: str
    name: str
    download_mbps: int
    upload_mbps: int
    monthly_price_cents: int


PLAN_CATALOGUE: tuple[PlanSpec, ...] = (
    PlanSpec("fiber-300", "Fiber 300", 300, 300, 4500),
    PlanSpec("fiber-1000", "Fiber 1 Gig", 1000, 1000, 6500),
    PlanSpec("fiber-2000", "Fiber 2 Gig", 2000, 2000, 9000),
)
