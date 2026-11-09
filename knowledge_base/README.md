# Knowledge base

Support documentation for Northwind Fiber, the fictional internet provider this project is built around. The agent answers customers from these documents and cites them.

## Authorship

The corpus is synthetic. Northwind Fiber does not exist, and neither do its devices (NW-G5, NW-G5e, NW-ONT2, NW-M2), error codes or policies. The documents were drafted with AI assistance from a written specification, and the project author reviewed and corrected them. They are written as an internal support wiki for agents, not as customer-facing marketing.

Some content is deliberately difficult for retrieval, because real support documentation is messy:

- Two gateways with similar names and different procedures: the NW-G5 and the older NW-G5e. Error code E-104 means something different on each.
- A superseded policy: "Service credit policy (2024, superseded)" sits next to the current "Service credit policy".
- A procedure split across two documents: the NW-G5 factory reset and the setup after it.
- Specific identifiers (model numbers, error codes such as E-104) that keyword search should match exactly.

## Format

One Markdown file per document. The file name (without `.md`) is the document id. Each file starts with YAML front matter:

```yaml
---
id: nw-g5-error-codes            # equals the file name
title: NW-G5 error codes         # equals the single '# ' heading
category: equipment              # equipment, troubleshooting, plans, billing, credits,
                                 # outages, appointments, moving or faq
applies_to: [NW-G5]              # optional: device names or plan IDs
status: current                  # current or superseded
superseded_by: other-doc-id      # required when superseded
last_reviewed: 2026-10-12
facts: [device.NW-G5]            # optional: system facts the document states
other_amounts: ["$1.50"]         # optional: example amounts that are not system facts
---
```

The body has one `# ` heading (the title), then `## ` sections, with `###` used sparingly. Each `## ` section covers one procedure or topic; retrieval splits documents on these boundaries. Section headings must be unique within a document, and `Introduction` is reserved for the text before the first section.

Superseded documents are ingested but excluded from retrieval by default.

## Consistency with the backoffice

Documents restate facts the systems enforce: plan prices and speeds, credit limits, booking rules and the installed gateway model. `uv run northwind-knowledge validate` checks every document against the backoffice plan catalogue and settings and the agent's approval policy:

- every fact named in `facts:` must appear in the body with its current value
- every dollar amount in the body must be a declared fact or listed in `other_amounts`
- a line naming one plan must not show another plan's price, and a table row for one plan must show its price
- device names must be known devices, and every serial number prefix must be followed on the same line by its digit count (`NWG5` followed by seven digits for the NW-G5, `NWG5E` followed by six digits for the NW-G5e), because the NW-G5 prefix alone also matches the start of every NW-G5e serial

Superseded documents keep their old values and are exempt from the value checks. The same check runs in the test suite, so a document that drifts from the system fails CI.

## Adding or changing a document

1. Write or edit the file as described above. When it states a price, limit or other system fact, list that fact in `facts:` (names are in `packages/knowledge/src/northwind_knowledge/facts.py`).
2. Run `uv run northwind-knowledge validate` and fix any problems.
