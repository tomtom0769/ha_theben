"""Home Assistant climate platform entrypoint."""

from .ha.climate import async_setup_entry

__all__ = ["async_setup_entry"]
