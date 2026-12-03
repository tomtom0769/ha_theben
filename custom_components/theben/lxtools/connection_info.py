"""Connection settings shared by LUXORliving interface implementations."""

from __future__ import annotations

from dataclasses import dataclass

from .lxhelpers import LXHelpers


@dataclass(frozen=True)
class ConnectionInfo:
    """Immutable endpoint, credential, and transport settings for an interface."""

    host: str
    username: str
    password: str
    timeout: int = 10
    verify_ssl: bool = True

    @property
    def base_url(self) -> str:
        """Normalized HTTP(S) base URL for the configured host."""
        return LXHelpers.normalize_ip1_base_url(self.host)
