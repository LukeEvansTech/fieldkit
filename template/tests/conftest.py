"""No test uses the channels, keys or settings of the shell it was started in: a faked failure
sends an alert, and with a real channel set it would be a real one."""

import os

import pytest


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch):
    for name in [n for n in os.environ if n.startswith(("MYAPP_", "APPRISE_", "APNS_"))]:
        monkeypatch.delenv(name)
