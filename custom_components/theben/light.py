"""Home Assistant light platform entrypoint."""

from .ha.light import async_setup_entry

__all__ = ["async_setup_entry"]
