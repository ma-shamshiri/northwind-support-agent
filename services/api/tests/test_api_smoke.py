import agent_core
import northwind_api


def test_package_imports_with_version() -> None:
    assert northwind_api.__version__ == "0.1.0"


def test_workspace_dependency_is_importable() -> None:
    # The api declares agent_core as a workspace dependency; this fails if the
    # workspace source wiring breaks.
    assert agent_core.__version__ == "0.1.0"
