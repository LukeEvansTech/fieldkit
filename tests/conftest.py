"""Every test starts without the developer's settings in its environment."""

import os
import re

import pytest

_SETTING = re.compile(
    r"^(APPRISE_URLS|APP_VERSION|[A-Z0-9]+_(DATA|DB|PUBLIC_URL|SIGN_OUT_URL|TZ|SMTP_\w+|MAIL_\w+|LLM_\w+))$"
)


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch):
    for name in [n for n in os.environ if _SETTING.match(n)]:
        monkeypatch.delenv(name)
