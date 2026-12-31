"""Settings from the environment. Every value has a default that works on a laptop.

``Common.load("OKIMONO")`` reads the settings every collector app has from ``OKIMONO_*`` variables.
An app keeps its own frozen dataclass for the rest and holds a ``Common`` alongside it.
``APPRISE_URLS``, ``APP_VERSION`` and the ``APNS_*`` settings carry no prefix.
"""

from __future__ import annotations

import base64
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path

log = logging.getLogger(__name__)


def _source(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def env_str(name: str, default: str = "", env: Mapping[str, str] | None = None) -> str:
    return _source(env).get(name, default).strip() or default


def env_int(name: str, default: int, env: Mapping[str, str] | None = None) -> int:
    """A value that is not a whole number stops the app at start-up; like ``env_float``'s, the
    error names the setting and never the value, which may have been meant for another one."""
    raw = _source(env).get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        raise ValueError(f"{name} is not a whole number") from None


def env_float(name: str, default: float, env: Mapping[str, str] | None = None) -> float:
    raw = _source(env).get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        raise ValueError(f"{name} is not a number") from None


def env_bool(name: str, default: bool, env: Mapping[str, str] | None = None) -> bool:
    raw = _source(env).get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off")


def env_bind(name: str, env: Mapping[str, str] | None = None) -> str:
    """The address ``serve`` listens on, by default this machine only. The app's image sets
    ``0.0.0.0``. A value that is not an IP address stops the app at start-up."""
    raw = env_str(name, "127.0.0.1", env)
    try:
        ip_address(raw)
    except ValueError:
        raise ValueError(f"{name} is not an IP address: {raw}") from None
    return raw


def _port(name: str, env: Mapping[str, str]) -> int:
    """A mail port that is not a number is -1, which ``mail.send`` answers with ``failed:``: an
    app that sends no mail must still start."""
    try:
        return env_int(name, 25, env)
    except ValueError:
        log.warning("%s is not a number: no mail can be sent until it is", name)
        return -1


def _apns_key(env: Mapping[str, str]) -> str:
    """``APNS_PRIVATE_KEY`` as written, else ``APNS_PRIVATE_KEY_B64`` decoded. A value that is
    not base64 stops the app at start-up; the error names the setting, never the value."""
    pem = env_str("APNS_PRIVATE_KEY", env=env)
    raw = env_str("APNS_PRIVATE_KEY_B64", env=env)
    if pem or not raw:
        return pem
    try:
        return base64.b64decode(raw, validate=True).decode().strip()
    except ValueError:
        raise ValueError("APNS_PRIVATE_KEY_B64 is not base64 of the key's PEM text") from None


@dataclass(frozen=True)
class Common:
    name: str
    data_dir: Path
    public_url: str
    timezone: str
    apprise_urls: str = field(repr=False)  # channel links hold credentials
    smtp_host: str
    smtp_port: int
    mail_from: str
    mail_to: str
    llm_url: str
    llm_key: str = field(repr=False)
    llm_model: str
    version: str
    db_file: Path | None = None  # set by ``load(db_path=...)``
    sign_out_url: str = ""  # where the sign-in in front of the app signs people out
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_key: str = field(default="", repr=False)  # the .p8 signing key, PEM text
    apns_topic: str = ""  # the phone app's bundle id
    maps_url: str = ""  # the shared maps service, for the ``map`` page macro
    apns_keep_days: int = 90  # a phone not seen for this long is dropped; 0 keeps them all

    @classmethod
    def load(
        cls,
        prefix: str,
        mail_to: str = "",
        *,
        env: Mapping[str, str] | None = None,
        data_dir: Path | str | None = None,
        db_path: Path | str | None = None,
        mkdir: bool = True,
    ) -> "Common":
        """``mail_to`` names the variable that holds the recipient, for an app whose deployment
        sets another (``mail_to="SAKUGA_DIGEST_TO"``); the default is ``<PREFIX>_MAIL_TO``.

        ``env`` is read in place of ``os.environ`` (an app that merges a ``.env`` file or old
        names passes its merged view; ``os.environ`` is not touched). ``data_dir`` replaces
        ``<PREFIX>_DATA``, and ``data_dir=""`` is the current directory (a set-but-empty
        variable is otherwise unset). ``db_path`` names the database file itself: ``db_path`` returns it, the
        data directory is its parent unless ``data_dir`` is given, and nothing is created. ``mkdir=False``
        creates nothing either."""
        p = prefix.upper().rstrip("_")
        v = _source(env)
        db_file = Path(db_path) if db_path else None
        if data_dir is not None:
            folder = Path(data_dir)
        elif db_file:
            folder = db_file.parent
        else:
            folder = Path(env_str(f"{p}_DATA", "data", v))
        s = cls(
            name=p.lower(),
            data_dir=folder,
            public_url=env_str(f"{p}_PUBLIC_URL", env=v).rstrip("/"),
            timezone=env_str(f"{p}_TZ", "Europe/London", env=v),
            apprise_urls=env_str("APPRISE_URLS", env=v),
            smtp_host=env_str(f"{p}_SMTP_HOST", env=v),
            smtp_port=_port(f"{p}_SMTP_PORT", v),
            mail_from=env_str(f"{p}_MAIL_FROM", env=v),
            mail_to=env_str(mail_to or f"{p}_MAIL_TO", env=v),
            llm_url=env_str(f"{p}_LLM_URL", env=v).rstrip("/"),
            llm_key=env_str(f"{p}_LLM_KEY", env=v),
            llm_model=env_str(f"{p}_LLM_MODEL", "claude", env=v),
            version=env_str("APP_VERSION", "0.0.0-dev", env=v),
            db_file=db_file,
            sign_out_url=env_str(f"{p}_SIGN_OUT_URL", env=v),
            apns_key_id=env_str("APNS_KEY_ID", env=v),
            apns_team_id=env_str("APNS_TEAM_ID", env=v),
            apns_key=_apns_key(v),
            apns_topic=env_str("APNS_TOPIC", env=v),
            maps_url=env_str("MAPS_URL", env=v).rstrip("/"),
            apns_keep_days=env_int("APNS_KEEP_DAYS", cls.apns_keep_days, v),
        )
        if mkdir and db_file is None:
            s.data_dir.mkdir(parents=True, exist_ok=True)
        return s

    @property
    def db_path(self) -> Path:
        return self.db_file or self.data_dir / f"{self.name}.db"

    @property
    def push_on(self) -> bool:
        """Apple push needs all four: key id, team id, signing key and topic."""
        return bool(self.apns_key_id and self.apns_team_id and self.apns_key and self.apns_topic)

    @property
    def mail_on(self) -> bool:
        """Email links must be absolute, so the public URL is required too."""
        return bool(
            self.smtp_host
            and self.mail_from
            and self.mail_to
            and self.public_url.startswith(("https://", "http://"))
        )

    def link(self, path: str) -> str:
        return f"{self.public_url}{path}" if self.public_url else path
