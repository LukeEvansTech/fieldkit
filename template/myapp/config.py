"""Settings from the environment. Every value has a default that works on a laptop."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fieldkit import guard, net
from fieldkit.config import Common, env_bind, env_str


@dataclass(frozen=True)
class Settings:
    common: Common
    # One sweep a day; the mail goes out at the end of a sweep that found something new.
    schedule: str
    # Hostnames the pages answer to: MYAPP_ALLOWED_HOSTS and the public URL; None accepts any.
    hosts: frozenset[str] | None
    # The address `serve` listens on. The Dockerfile sets it, so the container is reachable.
    bind_address: str

    @property
    def img_dir(self) -> Path:
        return self.common.data_dir / "img"


def load() -> Settings:
    common = Common.load("MYAPP")
    s = Settings(
        common=common,
        schedule=env_str("MYAPP_SCHEDULE", "0 7 * * *"),
        hosts=guard.allowed_hosts(env_str("MYAPP_ALLOWED_HOSTS"), common.public_url),
        bind_address=env_bind("MYAPP_BIND"),
    )
    s.img_dir.mkdir(parents=True, exist_ok=True)
    # Shops see who is asking: name the app and where its code is.
    net.set_agent(f"myapp/{s.common.version} (+https://github.com/LukeEvansTech/myapp)")
    return s
