"""Small shared helpers for LUXORliving interfaces."""

from __future__ import annotations

from urllib.parse import urlsplit

from .lxinterface import LXInterfaceConfigurationError


class LXHelpers:
    """Stateless utility methods shared by concrete LX interfaces."""

    @staticmethod
    def normalize_ip1_base_url(host_or_url: str) -> str:
        """Return a normalized HTTP(S) base URL for an IP1 hostname or address."""
        value = str(host_or_url).strip()
        if not value:
            raise LXInterfaceConfigurationError("missing_host")

        if "://" not in value:
            value = f"https://{value}"

        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise LXInterfaceConfigurationError("invalid_host")

        return value.rstrip("/")
