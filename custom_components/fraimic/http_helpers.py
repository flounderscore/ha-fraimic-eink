"""Shared HTTP helpers for Fraimic panel views."""

from __future__ import annotations

from typing import Any

from aiohttp import web
from homeassistant.components.http import KEY_HASS_USER
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .helpers import loaded_fraimic_entries


def require_admin(request: web.Request) -> None:
    """Reject requests without an authenticated Home Assistant admin."""
    user = request.get(KEY_HASS_USER)
    if user is None or not user.is_admin:
        raise web.HTTPForbidden(text="Admin required")


def require_loaded_entry(hass: HomeAssistant, entry_id: Any) -> ConfigEntry:
    """Resolve one loaded Fraimic entry or reject the HTTP request."""
    entry = next(
        (
            candidate
            for candidate in loaded_fraimic_entries(hass)
            if candidate.entry_id == entry_id
        ),
        None,
    )
    if entry is None:
        raise web.HTTPBadRequest(text="Unknown or unloaded entry_id")
    # A dashboard request means someone is looking at this frame; make sure
    # the state they see is not a days-old snapshot (see DASHBOARD_PROBE_MAX_AGE).
    runtime = getattr(entry, "runtime_data", None)
    if runtime is not None:
        runtime.coordinator.async_probe_if_stale()
    return entry
