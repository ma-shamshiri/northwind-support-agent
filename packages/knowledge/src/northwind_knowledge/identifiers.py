"""Identifiers such as model numbers and error codes, normalised for full-text search.

Postgres's default parser handles these badly. `E-104` becomes `e` and `-104` (read
as a negative integer), so a search for `E104` finds nothing. `NW-G5e` becomes
`nw-g5e`, `nw` and `g5e`, so the two gateways share the term `nw`.

Each identifier is therefore also indexed in one compact form, lowercase without the
hyphen (`e104`, `nwg5e`), through the `simple` configuration, which keeps a single
word intact. Queries apply the same normalisation, so `E-104`, `e-104` and `E104`
all meet on `e104`, while `nwg5` and `nwg5e` stay different words.

An identifier is a 1-4 letter prefix, a hyphen, and a suffix of letters and digits
containing at least one digit. Matching ignores case, so the whole of `NW-G5e`
(and a customer's `nw-g5e`) is kept rather than cut to `NW-G5`. The digit rule
keeps ordinary hyphenated words such as `Wi-Fi` or `re-enter` out.
"""

import re

_IDENTIFIER = re.compile(r"\b([a-z]{1,4})-([a-z0-9]*[0-9][a-z0-9]*)\b", re.IGNORECASE)


def identifiers(text: str) -> list[str]:
    """Compact forms of the identifiers in `text`, deduplicated, in order of appearance."""
    found: dict[str, None] = {}
    for match in _IDENTIFIER.finditer(text):
        found[f"{match.group(1)}{match.group(2)}".lower()] = None
    return list(found)


def strip_identifiers(text: str) -> str:
    """`text` without its identifiers, so the stemming parser does not split them."""
    return _IDENTIFIER.sub(" ", text)
