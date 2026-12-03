"""Home Assistant weather platform entrypoint."""

from .ha.weather import async_setup_entry

__all__ = ["async_setup_entry"]
