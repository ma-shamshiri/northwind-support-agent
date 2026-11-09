import pytest

from northwind_knowledge.identifiers import identifiers, strip_identifiers


def test_similar_models_give_distinct_identifiers() -> None:
    # Case-insensitive matching keeps the whole identifier: NW-G5e is never cut to NW-G5.
    assert identifiers("The NW-G5 gateway") == ["nwg5"]
    assert identifiers("The NW-G5e gateway") == ["nwg5e"]
    assert set(identifiers("NW-G5")).isdisjoint(identifiers("NW-G5e"))


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        # Customer spellings: case and the hyphen do not matter; the model does.
        ("my nw-g5e keeps blinking", ["nwg5e"]),
        ("NW-G5E reset", ["nwg5e"]),
        ("nw-g5 lights", ["nwg5"]),
        ("error E-104 on screen", ["e104"]),
        ("e-104", ["e104"]),
    ],
)
def test_query_side_uses_the_same_forms(query: str, expected: list[str]) -> None:
    assert identifiers(query) == expected


def test_identifiers_need_a_digit() -> None:
    assert identifiers("Wi-Fi drops, re-enter the password, set-up guide") == []


def test_several_identifiers_deduplicated_in_order() -> None:
    text = "E-104 on the NW-G5; check the NW-ONT2. E-104 again, then NW-M2."
    assert identifiers(text) == ["e104", "nwg5", "nwont2", "nwm2"]


def test_strip_identifiers() -> None:
    assert strip_identifiers("reset the NW-G5e now").split() == ["reset", "the", "now"]
