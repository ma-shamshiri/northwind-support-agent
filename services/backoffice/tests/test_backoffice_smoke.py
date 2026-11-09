import northwind_backoffice


def test_package_imports_with_version() -> None:
    assert northwind_backoffice.__version__ == "0.1.0"
