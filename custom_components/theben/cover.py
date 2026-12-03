"""Home Assistant cover platform entrypoint."""

from .ha.cover import async_setup_entry

__all__ = ["async_setup_entry"]
