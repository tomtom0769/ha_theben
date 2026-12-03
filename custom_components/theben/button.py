"""Home Assistant button platform entrypoint."""

from .ha.button import async_setup_entry

__all__ = ["async_setup_entry"]
