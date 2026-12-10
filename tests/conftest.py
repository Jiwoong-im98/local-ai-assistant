"""pytest 설정. integration 마커 테스트는 `-m integration` 을 줄 때만 실행한다."""
import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: 실제 Ollama 등 외부 자원이 필요한 테스트")


def pytest_collection_modifyitems(config, items):
    if "integration" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="integration 테스트: -m integration 으로 실행")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
