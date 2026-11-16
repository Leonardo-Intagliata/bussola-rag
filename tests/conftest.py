import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "integration: richiede rag-api in esecuzione su localhost:8080"
    )
