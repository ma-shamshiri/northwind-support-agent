"""Agent approval policy: the limits above which an action needs a human operator.

The policy is enforced by the agent graph from milestone 7. It is defined now so the
knowledge base consistency check (packages/knowledge) can compare documents against
the real value. It sits well below the backoffice's hard limits
(northwind_backoffice.config), which stop requests the agent should never make.
"""

# A service credit above this amount needs operator approval; at or below it the
# agent may issue the credit itself. $10.
CREDIT_APPROVAL_THRESHOLD_CENTS = 1000
