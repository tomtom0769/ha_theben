"""Home Assistant binary-sensor platform entrypoint."""

from .ha.binary_sensor import async_setup_entry

__all__ = ["async_setup_entry"]
