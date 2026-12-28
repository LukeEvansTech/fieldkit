"""Every test starts without the developer's settings in its environment, and without
another test's alert history or counts."""

import os
import re

import pytest
from fieldkit import clients, llm, notify, read_sizes, testing, traffic

offline = pytest.fixture(autouse=True)(testing.offline)

_SETTING = re.compile(
    r"^(APPRISE_\w+|APNS_\w+|APP_VERSION|[A-Z0-9]+_(DATA|DB|PUBLIC_URL|SIGN_OUT_URL|TZ|SMTP_\w+|MAIL_\w+|LLM_\w+))$"
)


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch):
    for name in [n for n in os.environ if _SETTING.match(n)]:
        monkeypatch.delenv(name)
    monkeypatch.setitem(notify._HISTORY, "db", None)  # pylint: disable=protected-access
    clients.reset()
    traffic.reset()
    read_sizes.reset()
    llm._unkept.clear()  # pylint: disable=protected-access
