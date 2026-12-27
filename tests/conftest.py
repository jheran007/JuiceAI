import pytest

from juice.config import SETTINGS


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path_factory, monkeypatch):
    """Tests must not read the developer's own Juice settings or chats."""
    for spec in SETTINGS.values():
        monkeypatch.delenv(spec["env"], raising=False)
    monkeypatch.setenv("JUICE_HOME", str(tmp_path_factory.mktemp("juice-home")))
