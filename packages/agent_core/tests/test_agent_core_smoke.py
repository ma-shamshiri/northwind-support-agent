import agent_core


def test_package_imports_with_version() -> None:
    assert agent_core.__version__ == "0.1.0"
