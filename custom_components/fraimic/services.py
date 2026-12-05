"""Services for the Fraimic E-Ink Canvas integration.

Provides ``fraimic.upload_image`` which accepts an ordinary image (file path,
URL, or a camera/image entity), converts it to the frame's raw ``.bin`` format,
and uploads it.
"""

from __future__ import annotations

import hashlib
import logging
import time
from contextlib import nullcontext
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import (
    FraimicApiError,
    FraimicClient,
    FraimicConnectionError,
    FraimicError,
    FraimicTimeoutError,
)
from .cloud import FraimicCloudAuthError, FraimicCloudClient, FraimicCloudError
from .const import (
    ATTR_CAPTION,
    ATTR_CONFIG_ENTRY,
    ATTR_CONTRAST,
    ATTR_DITHER,
    ATTR_FIT,
    ATTR_IMAGE_ENTITY,
    ATTR_LIBRARY_IMAGE,
    ATTR_MODE,
    ATTR_PATH,
    ATTR_PREVIEW_ONLY,
    ATTR_PROVIDER,
    ATTR_QUERY,
    ATTR_ROTATE,
    ATTR_SATURATION,
    ATTR_SCENE_NAME,
    ATTR_SCREEN,
    ATTR_SCREEN_ID,
    ATTR_SHARPEN,
    ATTR_TONE,
    ATTR_URL,
    CLOUD_WAKE_WINDOW,
    CONF_CLOUD_EMAIL,
    CONF_CLOUD_PASSWORD,
    CONF_DELIVERY_MODE,
    CONF_HEIGHT,
    CONF_ROTATION,
    CONF_WIDTH,
    DEFAULT_CONTRAST,
    DEFAULT_HEIGHT,
    DEFAULT_ROTATION,
    DEFAULT_SATURATION,
    DEFAULT_SHARPEN,
    DEFAULT_TONE,
    DEFAULT_WIDTH,
    DELIVERY_HYBRID,
    DITHER_MODES,
    DOMAIN,
    FIT_COVER,
    FIT_MODES,
    LOCAL_REDRAW_SECONDS,
    MAX_BIN_SIZE,
    MODE_AUTO,
    MODE_NONE,
    PLAYLIST_TONE_VALUES,
    PROVIDER_KEYS,
    PROVIDER_SHUFFLE,
    SERVICE_CANCEL_SCHEDULED_SEND,
    SERVICE_LIST_SCHEDULED_SENDS,
    SERVICE_RENDER_SCREEN,
    SERVICE_SCHEDULE_SEND,
    SERVICE_SEND_SCENE,
    SERVICE_CREATE_ART,
    SERVICE_IMPORT_CREATIONS,
    SERVICE_SET_AUTO_MODE,
    SERVICE_SHOW_ONLINE_IMAGE,
    SERVICE_UPDATE_ALBUM,
    SERVICE_UPLOAD_BIN,
    SERVICE_UPLOAD_IMAGE,
    frame_bin_size,
)
from .coordinator import FraimicConfigEntry
from .delivery import async_use_cloud
from .image_convert import bin_to_png, convert_image, is_valid_bin
from .library import get_library
from .power import (
    AUTOMATIC_TRIGGERS, DEFER_REASONS, SKIP_COALESCED, SKIP_DUPLICATE, TRIGGER_MANUAL,
    TRIGGER_OVERLAY, TRIGGER_OVERLAY_RESTORE,
)
from .render.display import async_show_screen
from .render.schema import SCREEN_SCHEMA, screen_from_dict
from .scenes import get_scene_manager
from .scheduled_events import RECURRENCE_NONE, RECURRENCES, get_scheduled_events
from .screens import AmbiguousScreenNameError, screen_by_key
from .source import async_get_source_bytes

_LOGGER = logging.getLogger(__name__)

ERR_NO_FRAIMIC_FRAME = "No Fraimic frame is set up"


class CloudDeliveryError(HomeAssistantError):
    """The Fraimic cloud rejected or could not take a delivery (transient)."""


class FrameUploadError(HomeAssistantError):
    """Raised when conversion succeeded but the frame upload failed."""


def begin_external_upload(entry):
    """Block playlist work while a manual upload is being prepared."""
    scheduler = getattr(entry.runtime_data, "scheduler", None)
    if scheduler is None:
        return None
    if scheduler.busy:
        raise HomeAssistantError("A playlist upload is already in progress")
    scheduler.begin_external_upload()
    return scheduler


def finish_external_upload(scheduler, *, uploaded: bool, hold: bool = True) -> None:
    """Release a manual-upload guard and optionally hold the playlist."""
    if scheduler is not None:
        scheduler.finish_external_upload(uploaded=uploaded, hold=hold)


def _require_one_source(data: dict) -> dict:
    """Ensure exactly one image source was provided."""
    sources = [
        k
        for k in (ATTR_PATH, ATTR_URL, ATTR_IMAGE_ENTITY, ATTR_LIBRARY_IMAGE)
        if data.get(k)
    ]
    if not sources:
        raise vol.Invalid(
            f"Provide one image source: {ATTR_PATH}, {ATTR_URL}, "
            f"{ATTR_IMAGE_ENTITY}, or {ATTR_LIBRARY_IMAGE}"
        )
    return data


UPLOAD_IMAGE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
            vol.Exclusive(ATTR_PATH, "source"): cv.string,
            vol.Exclusive(ATTR_URL, "source"): cv.url,
            vol.Exclusive(ATTR_IMAGE_ENTITY, "source"): cv.entity_id,
            vol.Exclusive(ATTR_LIBRARY_IMAGE, "source"): cv.string,
            # All processing params are optional with NO schema default — when a
            # call omits one, the frame's per-entry option (then the global
            # default) is used. This is what makes them configurable per frame.
            vol.Optional(ATTR_FIT): vol.In(FIT_MODES),
            vol.Optional(ATTR_ROTATE): vol.All(
                vol.Coerce(int), vol.In((0, 90, 180, 270))
            ),
            vol.Optional(ATTR_MODE): vol.In(DITHER_MODES),
            vol.Optional(ATTR_SATURATION): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=3.0)
            ),
            vol.Optional(ATTR_CONTRAST): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=3.0)
            ),
            vol.Optional(ATTR_SHARPEN): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=100.0)
            ),
            vol.Optional(ATTR_TONE): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=100.0)
            ),
            # Deprecated boolean kept for backward compatibility; superseded by `mode`.
            vol.Optional(ATTR_DITHER): cv.boolean,
            vol.Optional(ATTR_PREVIEW_ONLY, default=False): cv.boolean,
        }
    ),
    _require_one_source,
)


def _require_screen_or_id(data: dict) -> dict:
    if (ATTR_SCREEN in data) == (ATTR_SCREEN_ID in data):
        raise vol.Invalid(
            f"Provide exactly one of {ATTR_SCREEN} (inline definition) or "
            f"{ATTR_SCREEN_ID} (a stored screen's id or name)"
        )
    return data


RENDER_SCREEN_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
            vol.Exclusive(ATTR_SCREEN, "screen"): vol.All(dict, SCREEN_SCHEMA),
            vol.Exclusive(ATTR_SCREEN_ID, "screen"): cv.string,
            vol.Optional(ATTR_PREVIEW_ONLY, default=False): cv.boolean,
        }
    ),
    _require_screen_or_id,
)

SHOW_ONLINE_IMAGE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_PROVIDER): vol.In((*PROVIDER_KEYS, PROVIDER_SHUFFLE)),
        vol.Optional(ATTR_QUERY): cv.string,
        vol.Optional(ATTR_CAPTION, default=False): cv.boolean,
        vol.Optional(ATTR_PREVIEW_ONLY, default=False): cv.boolean,
    }
)


def _resolve_mode(data: dict, options: dict) -> str:
    """Pick the dither mode: call > legacy ``dither`` bool > frame option > auto."""
    if data.get(ATTR_MODE):
        return data[ATTR_MODE]
    if ATTR_DITHER in data:
        return MODE_AUTO if data[ATTR_DITHER] else MODE_NONE
    return options.get(ATTR_MODE, MODE_AUTO)


ATTR_AT = "at"
ATTR_RECURRENCE = "recurrence"
ATTR_NAME = "name"
ATTR_EVENT_ID = "event_id"
ATTR_ALL = "all"

SCHEDULE_SEND_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required(ATTR_AT): cv.datetime,
            vol.Optional(ATTR_RECURRENCE, default=RECURRENCE_NONE): vol.In(RECURRENCES),
            vol.Optional(ATTR_NAME): cv.string,
            vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
            vol.Exclusive(ATTR_SCENE_NAME, "target"): cv.string,
            vol.Exclusive(ATTR_PATH, "source"): cv.string,
            vol.Exclusive(ATTR_URL, "source"): cv.url,
            vol.Exclusive(ATTR_IMAGE_ENTITY, "source"): cv.entity_id,
            vol.Exclusive(ATTR_LIBRARY_IMAGE, "source"): cv.string,
            vol.Optional(ATTR_FIT): vol.In(FIT_MODES),
            vol.Optional(ATTR_ROTATE): vol.All(
                vol.Coerce(int), vol.In((0, 90, 180, 270))
            ),
            vol.Optional(ATTR_MODE): vol.In(DITHER_MODES),
            vol.Optional(ATTR_SATURATION): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=3.0)
            ),
            vol.Optional(ATTR_CONTRAST): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=3.0)
            ),
            vol.Optional(ATTR_SHARPEN): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=100.0)
            ),
            vol.Optional(ATTR_TONE): vol.All(
                vol.Coerce(float), vol.Range(min=0.0, max=100.0)
            ),
        },
        extra=vol.PREVENT_EXTRA,
    ),
)

CANCEL_SCHEDULED_SEND_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_EVENT_ID): cv.string,
        vol.Optional(ATTR_ALL, default=False): cv.boolean,
    }
)

_OVERRIDE_KEYS = (
    ATTR_FIT,
    ATTR_ROTATE,
    ATTR_MODE,
    ATTR_SATURATION,
    ATTR_CONTRAST,
    ATTR_SHARPEN,
    ATTR_TONE,
)


async def _async_handle_schedule_send(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.schedule_send``."""
    hass = call.hass
    manager = get_scheduled_events(hass)
    if manager is None:
        raise ServiceValidationError(ERR_NO_FRAIMIC_FRAME)

    scene = call.data.get(ATTR_SCENE_NAME)
    source = {
        key: call.data[attr]
        for key, attr in (
            ("path", ATTR_PATH),
            ("url", ATTR_URL),
            ("image_entity", ATTR_IMAGE_ENTITY),
            ("library_image", ATTR_LIBRARY_IMAGE),
        )
        if attr in call.data
    }
    if scene is None and not source:
        raise ServiceValidationError(
            "Provide an image source (path, url, image_entity, library_image) "
            "or a scene to activate"
        )
    if scene is not None and source:
        raise ServiceValidationError("Give either a scene or an image source, not both")

    entry_id = None
    if scene is None:
        entry_id = _resolve_entry(hass, call).entry_id

    event_id = await manager.async_add(
        name=call.data.get(ATTR_NAME),
        when=call.data[ATTR_AT],
        recurrence=call.data[ATTR_RECURRENCE],
        entry_id=entry_id,
        scene=scene,
        source=source,
        overrides={k: call.data[k] for k in _OVERRIDE_KEYS if k in call.data},
    )
    if call.return_response:
        return {"event_id": event_id}
    return None


async def _async_handle_cancel_scheduled_send(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.cancel_scheduled_send``."""
    manager = get_scheduled_events(call.hass)
    if manager is None:
        raise ServiceValidationError(ERR_NO_FRAIMIC_FRAME)
    event_id = call.data.get(ATTR_EVENT_ID)
    if event_id is None and not call.data.get(ATTR_ALL):
        raise ServiceValidationError("Give an event_id, or set all: true")
    count = await manager.async_cancel(event_id)
    if call.return_response:
        return {"cancelled": count}
    return None


async def _async_handle_list_scheduled_sends(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.list_scheduled_sends``."""
    manager = get_scheduled_events(call.hass)
    if manager is None:
        raise ServiceValidationError(ERR_NO_FRAIMIC_FRAME)
    return {"events": manager.as_list()}


ATTR_ALBUM_ID = "album_id"
ATTR_DESCRIPTION = "description"
ATTR_ACTIVE = "active"
ATTR_PLAYBACK_MODE = "playback_mode"
ATTR_SCHEDULE = "schedule"

UPDATE_ALBUM_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_ALBUM_ID): cv.string,
        vol.Optional(ATTR_NAME): cv.string,
        vol.Optional(ATTR_DESCRIPTION): cv.string,
        vol.Optional(ATTR_ACTIVE): cv.boolean,
        vol.Optional(ATTR_PLAYBACK_MODE): vol.In(("sequential", "random")),
        vol.Optional(ATTR_SCHEDULE): dict,
    }
)


async def _async_confirm_album_update(
    client: FraimicClient, album_id: str, payload: dict, reply_error: FraimicError
) -> dict:
    """Re-read an album after an unclear PUT reply; raise unless it changed."""
    try:
        albums = await client.get_albums()
    except FraimicError as err:
        raise HomeAssistantError(
            f"Album update is unconfirmed ({reply_error}) and re-reading failed: {err}"
        ) from err
    album = next((a for a in albums if str(a.get("id")) == album_id), None)

    def applied(key: str, value: Any) -> bool:
        current = album.get(key) if album is not None else None
        if isinstance(value, dict) and isinstance(current, dict):
            return all(current.get(k) == v for k, v in value.items())
        return current == value

    if album is None or not all(applied(k, v) for k, v in payload.items()):
        raise HomeAssistantError(
            f"Album update failed ({reply_error}); the album is unchanged"
        )
    return album


async def _async_handle_update_album(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.update_album`` (partial edit, cloud proxied).

    Read-modify-write: the Fraimic cloud does NOT merge the ``schedule``
    object — a PUT with a partial schedule nulls every omitted field — so the
    current album is fetched first and the full schedule shape is always sent.
    """
    hass = call.hass
    entry = _resolve_entry(hass, call)
    client = entry.runtime_data.client
    album_id = call.data[ATTR_ALBUM_ID]

    try:
        albums = await client.get_albums()
    except FraimicError as err:
        raise HomeAssistantError(
            f"Could not read albums (the frame needs internet access): {err}"
        ) from err
    album = next(
        (a for a in albums if isinstance(a, dict) and str(a.get("id")) == album_id),
        None,
    )
    if album is None:
        raise ServiceValidationError(f"No album with id {album_id} on this account")

    payload: dict = {}
    for attr, key in (
        (ATTR_NAME, "name"),
        (ATTR_DESCRIPTION, "description"),
        (ATTR_ACTIVE, "active"),
        (ATTR_PLAYBACK_MODE, "playback_mode"),
    ):
        if attr in call.data:
            payload[key] = call.data[attr]
    if ATTR_SCHEDULE in call.data:
        payload["schedule"] = call.data[ATTR_SCHEDULE]
    elif album.get("schedule") is not None:
        # Not being edited — resend the existing schedule in full so the
        # cloud's non-merging PUT can't null it.
        payload["schedule"] = album["schedule"]
    if not payload:
        raise ServiceValidationError("Nothing to update — give at least one field")

    try:
        result = await client.update_album(album_id, payload)
    except FraimicApiError as err:
        raise HomeAssistantError(f"Album update failed: {err}") from err
    except FraimicError as err:
        # A lost or garbled reply: the proxy has no transaction ID, so check
        # whether the edit landed instead of retrying it.
        entry.runtime_data.coordinator.expire_albums_cache()
        result = await _async_confirm_album_update(client, album_id, payload, err)
    entry.runtime_data.coordinator.expire_albums_cache()
    if call.return_response:
        return {
            "album": {
                k: result.get(k)
                for k in ("id", "name", "active")
                if isinstance(result, dict) and k in result
            }
        }
    return None


UPLOAD_BIN_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_PATH): cv.string,
    }
)


def async_setup_services(hass: HomeAssistant) -> None:
    """Register integration services (idempotent)."""
    if hass.services.has_service(DOMAIN, SERVICE_UPLOAD_IMAGE):
        return
    hass.services.async_register(
        DOMAIN, "show_temporary_overlay", _async_handle_temporary_overlay,
        schema=vol.Schema({
            vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
            vol.Required("overlays"): [dict],
            vol.Optional("duration", default=5400): vol.All(vol.Coerce(int), vol.Range(min=1, max=86400)),
            vol.Optional("preview_only", default=False): cv.boolean,
            vol.Optional("refresh_interval", default=60): vol.All(vol.Coerce(int), vol.Any(0, vol.Range(min=60, max=3600))),
        }),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "update_temporary_overlay", _async_handle_update_overlay,
        schema=vol.Schema({
            vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
            vol.Optional("overlays"): [dict],
        }),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "clear_temporary_overlay", _async_handle_clear_overlay,
        schema=vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "set_awake_window", _async_handle_set_awake_window,
        schema=vol.Schema({
            vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
            vol.Required("start"): cv.datetime,
            vol.Required("end"): cv.datetime,
            vol.Optional("standby_from"): cv.datetime,
            vol.Optional("repeat_daily", default=False): cv.boolean,
        }),
    )
    hass.services.async_register(
        DOMAIN, "clear_awake_window", _async_handle_clear_awake_window,
        schema=vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPLOAD_BIN,
        _async_handle_upload_bin,
        schema=UPLOAD_BIN_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPLOAD_IMAGE,
        _async_handle_upload_image,
        schema=UPLOAD_IMAGE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RENDER_SCREEN,
        _async_handle_render_screen,
        schema=RENDER_SCREEN_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_SCENE,
        _async_handle_send_scene,
        schema=SEND_SCENE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SHOW_ONLINE_IMAGE,
        _async_handle_show_online_image,
        schema=SHOW_ONLINE_IMAGE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SCHEDULE_SEND,
        _async_handle_schedule_send,
        schema=SCHEDULE_SEND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CANCEL_SCHEDULED_SEND,
        _async_handle_cancel_scheduled_send,
        schema=CANCEL_SCHEDULED_SEND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_SCHEDULED_SENDS,
        _async_handle_list_scheduled_sends,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_ALBUM,
        _async_handle_update_album,
        schema=UPDATE_ALBUM_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_AUTO_MODE,
        _async_handle_set_auto_mode,
        schema=SET_AUTO_MODE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_IMPORT_CREATIONS,
        _async_handle_import_creations,
        schema=vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_ART,
        _async_handle_create_art,
        schema=CREATE_ART_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


SET_AUTO_MODE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Optional("end_of_queue"): vol.In(("stop", "repeat", "auto")),
        vol.Optional("sources"): [dict],
        vol.Optional("cadence"): cv.string,
        vol.Optional("interval"): cv.positive_time_period,
        vol.Optional("times"): [cv.string],
        vol.Optional("days"): [cv.string],
        vol.Optional("active_hours"): dict,
        vol.Optional("avoid_repeats_days"): vol.Coerce(int),
        vol.Optional("orientation"): cv.string,
        vol.Optional("caption"): cv.boolean,
        vol.Optional("tone"): cv.string,
        vol.Optional("fit"): cv.string,
        vol.Optional("overlays"): cv.string,
        vol.Optional("new_picks", default=False): cv.boolean,
    }
)


async def _async_handle_set_auto_mode(call: ServiceCall) -> None:
    """Handle ``fraimic.set_auto_mode`` (partial update)."""
    entry = _resolve_entry(call.hass, call)
    scheduler = entry.runtime_data.scheduler
    if scheduler is None:
        raise ServiceValidationError("Playback is not loaded for this frame")
    patch = {
        key: value
        for key, value in call.data.items()
        if key not in (ATTR_CONFIG_ENTRY, "end_of_queue", "new_picks")
    }
    if "interval" in patch:
        patch["interval"] = int(patch["interval"].total_seconds())
    if "times" in patch:
        # The UI's time selector sends HH:MM:SS.
        patch["times"] = [value[:5] for value in patch["times"]]
    if patch.get("active_hours") == {}:
        patch["active_hours"] = None
    if patch.get("fit") == "default":
        patch["fit"] = None
    try:
        scheduler.auto.updated(patch)
    except vol.Invalid as err:
        raise ServiceValidationError(f"Invalid auto mode settings: {err}") from err
    if patch or call.data["new_picks"]:
        await scheduler.async_set_auto(patch, new_picks=call.data["new_picks"])
    if end_action := call.data.get("end_of_queue"):
        await scheduler.async_set_playback(end_action=end_action)


async def _async_handle_import_creations(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.import_creations``: copy voice creations into the library."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from .creations import CreationImportError, async_import_creations

    entry = _resolve_entry(call.hass, call)
    library = get_library(call.hass)
    if library is None:
        raise HomeAssistantError("The Fraimic library is not loaded")
    if entry.runtime_data.cloud is not None:
        client = entry.runtime_data.cloud.client
    else:
        email = entry.options.get(CONF_CLOUD_EMAIL)
        password = entry.options.get(CONF_CLOUD_PASSWORD)
        if not (email and password):
            raise ServiceValidationError(
                "Sign in to the Fraimic account in this frame's options first"
            )
        client = FraimicCloudClient(async_get_clientsession(call.hass), email, password)
    try:
        result = await async_import_creations(library, client)
    except FraimicCloudAuthError as err:
        raise HomeAssistantError(f"The Fraimic account sign-in failed: {err}") from err
    except (CreationImportError, FraimicCloudError) as err:
        raise HomeAssistantError(f"Could not read the Fraimic gallery: {err}") from err
    return result.as_dict()


CREATE_ART_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required("prompt"): vol.All(cv.string, vol.Length(min=1, max=2000)),
        vol.Optional("style"): cv.string,
        vol.Optional("model"): cv.string,
        vol.Optional("show", default=True): cv.boolean,
    }
)


async def _async_handle_create_art(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.create_art``: make a picture, save it, optionally show it."""
    from .ai_manager import get_ai_manager

    hass = call.hass
    entry = _resolve_entry(hass, call)
    manager = get_ai_manager(hass)
    library = get_library(hass)
    if manager is None or library is None:
        raise HomeAssistantError("Fraimic is not loaded")
    if not manager.settings.configured:
        raise ServiceValidationError("Set up AI art in the Fraimic panel first (⋮ > AI art)")
    scheduler = begin_external_upload(entry) if call.data["show"] else None
    shown = False
    try:
        image, metadata = await manager.async_create(
            entry,
            call.data["prompt"],
            source="automation",
            style=call.data.get("style"),
            model=call.data.get("model"),
        )
        if call.data["show"]:
            shown = await library.async_send_to_entry(image.image_id, entry)
    finally:
        finish_external_upload(scheduler, uploaded=shown)
    return {
        "image_id": image.image_id,
        "prompt": metadata["prompt"],
        "model": metadata["model"],
        "cost": metadata["cost"],
        "seconds": metadata["seconds"],
        "shown": shown,
    }


async def _async_handle_temporary_overlay(call: ServiceCall) -> ServiceResponse:
    entry = _resolve_entry(call.hass, call)
    try:
        return await entry.runtime_data.temporary_overlays.async_show(
            call.data["overlays"], call.data["duration"],
            preview_only=call.data["preview_only"],
            refresh_interval=call.data["refresh_interval"],
        )
    except (ValueError, TypeError) as err:
        raise ServiceValidationError(str(err)) from err


async def _async_handle_clear_overlay(call: ServiceCall) -> ServiceResponse:
    return await _resolve_entry(call.hass, call).runtime_data.temporary_overlays.async_clear()


async def _async_handle_update_overlay(call: ServiceCall) -> ServiceResponse:
    entry = _resolve_entry(call.hass, call)
    try:
        return await entry.runtime_data.temporary_overlays.async_update(call.data.get("overlays"))
    except (ValueError, TypeError) as err:
        raise ServiceValidationError(str(err)) from err


def _awake_window(call: ServiceCall):
    window = _resolve_entry(call.hass, call).runtime_data.awake_window
    if window is None:
        raise ServiceValidationError(
            "Awake windows need Hybrid delivery with a signed-in Fraimic account"
        )
    return window


async def _async_handle_set_awake_window(call: ServiceCall) -> None:
    from homeassistant.util import dt as dt_util

    start = dt_util.as_utc(call.data["start"])
    end = dt_util.as_utc(call.data["end"])
    if not start < end or (end - start).total_seconds() > 86400:
        raise ServiceValidationError("The window must end after it starts, within 24 hours")
    if end <= dt_util.utcnow():
        raise ServiceValidationError("The window has already ended")
    standby = call.data.get("standby_from")
    if standby is not None and not dt_util.as_utc(standby) <= start:
        raise ServiceValidationError("Standby must begin before the window starts")
    await _awake_window(call).async_set(
        start,
        end,
        standby_from=None if standby is None else dt_util.as_utc(standby),
        repeat_daily=call.data["repeat_daily"],
    )


async def _async_handle_clear_awake_window(call: ServiceCall) -> None:
    await _awake_window(call).async_clear()


def _resolve_entry(hass: HomeAssistant, call: ServiceCall) -> FraimicConfigEntry:
    """Return the loaded Fraimic config entry targeted by the call."""
    entry_id = call.data.get(ATTR_CONFIG_ENTRY)
    loaded = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if entry_id is not None:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(f"No Fraimic config entry with id {entry_id}")
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError("That Fraimic frame is not currently loaded")
        return entry
    if not loaded:
        raise ServiceValidationError("No Fraimic frame is set up")
    if len(loaded) > 1:
        raise ServiceValidationError(
            "Multiple Fraimic frames are configured; specify config_entry_id"
        )
    return loaded[0]


def _source_title(data: dict) -> str:
    """Short human label for the send_status sensor."""
    if path := data.get(ATTR_PATH):
        return path.rsplit("/", 1)[-1]
    if url := data.get(ATTR_URL):
        return url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1] or "image"
    if entity_id := data.get(ATTR_IMAGE_ENTITY):
        return entity_id
    return "image"


async def _async_handle_upload_image(call: ServiceCall) -> None:
    """Handle the ``fraimic.upload_image`` service call."""
    hass = call.hass
    entry = _resolve_entry(hass, call)
    if call.data.get(ATTR_PREVIEW_ONLY):
        await _async_preview_upload_image(hass, entry, call.data)
        return
    scheduler = begin_external_upload(entry)
    uploaded = False
    try:
        if image_id := call.data.get(ATTR_LIBRARY_IMAGE):
            # Library sends reuse the render cache and honour saved crops.
            library = get_library(hass)
            if library is None:
                raise ServiceValidationError("The Fraimic library is not set up")
            uploaded = await library.async_send_to_entry(image_id, entry, dict(call.data))
            return
        raw = await async_get_source_bytes(
            hass,
            path=call.data.get(ATTR_PATH),
            url=call.data.get(ATTR_URL),
            entity_id=call.data.get(ATTR_IMAGE_ENTITY),
        )
        result = await async_render_and_upload(
            hass,
            entry,
            raw,
            dict(call.data),
            hold_playlist=False,
            queue_if_asleep=True,
            title=_source_title(call.data),
        )
        uploaded = result.get("uploaded", True)
        if result.get("displayed", uploaded):
            entry.runtime_data.last_art = None
            entry.runtime_data.media_title = None
            entry.runtime_data.coordinator.async_update_listeners()
    finally:
        finish_external_upload(scheduler, uploaded=uploaded)


async def _async_handle_upload_bin(call: ServiceCall) -> None:
    """Handle ``fraimic.upload_bin``: send a pre-converted frame buffer as is.

    The file is the panel's native, already dithered and packed buffer, so none
    of the conversion pipeline (palette, dither, preprocessing, rotation) runs.
    It must be exactly the frame's buffer size and hold only Spectra 6 ink
    values. Frame overlays and the low-battery badge are still drawn on top.
    """
    hass = call.hass
    entry = _resolve_entry(hass, call)
    width = entry.data.get(CONF_WIDTH, DEFAULT_WIDTH)
    height = entry.data.get(CONF_HEIGHT, DEFAULT_HEIGHT)
    expected = frame_bin_size(width, height)
    path = call.data[ATTR_PATH]
    base_rotation = entry.options.get(CONF_ROTATION, DEFAULT_ROTATION)
    # Take the guard before the first await so a playlist transition cannot
    # start while the file is read and the preview is built.
    scheduler = begin_external_upload(entry)
    uploaded = False
    try:
        raw = await async_get_source_bytes(hass, path=path)
        if len(raw) != expected:
            raise ServiceValidationError(
                f"{path} is {len(raw)} bytes but this {width}x{height} frame needs "
                f"exactly {expected} bytes"
            )
        # The firmware draws and caches any byte pattern as its last image.
        if not await hass.async_add_executor_job(is_valid_bin, raw, width, height):
            raise ServiceValidationError(
                f"{path} has pixel values outside the frame's six Spectra 6 inks"
            )
        preview_png = await hass.async_add_executor_job(
            bin_to_png, raw, width, height, (-base_rotation) % 360
        )
        result = await async_render_and_upload(
            hass,
            entry,
            raw,
            {},
            hold_playlist=False,
            queue_if_asleep=True,
            title=_source_title(call.data),
            rendered=(raw, preview_png, "bin"),
        )
        uploaded = result.get("uploaded", True)
        if result.get("displayed", uploaded):
            entry.runtime_data.last_art = None
            entry.runtime_data.media_title = None
            entry.runtime_data.coordinator.async_update_listeners()
    finally:
        finish_external_upload(scheduler, uploaded=uploaded)


async def _async_preview_upload_image(hass, entry, data: dict) -> None:
    """Convert an ``upload_image`` source for the screen preview only.

    Nothing reaches the frame: no upload, queue, playlist hold, or
    send_status change. The main preview keeps showing what is on the glass.
    """
    if image_id := data.get(ATTR_LIBRARY_IMAGE):
        library = get_library(hass)
        if library is None:
            raise ServiceValidationError("The Fraimic library is not set up")
        rendered = await library.async_render_for_entry(image_id, entry, dict(data))
    else:
        raw = await async_get_source_bytes(
            hass,
            path=data.get(ATTR_PATH),
            url=data.get(ATTR_URL),
            entity_id=data.get(ATTR_IMAGE_ENTITY),
        )
        rendered = await async_convert_for_entry(hass, entry, raw, dict(data))
    _bin, preview_png, mode = rendered
    preview = entry.runtime_data.screen_preview_image
    if preview_png and preview is not None:
        preview.set_preview(preview_png, mode)


async def _async_handle_render_screen(call: ServiceCall) -> ServiceResponse:
    """Handle the ``fraimic.render_screen`` service call."""
    hass = call.hass
    entry = _resolve_entry(hass, call)
    if (key := call.data.get(ATTR_SCREEN_ID)) is not None:
        try:
            screen = screen_by_key(entry, key)
        except AmbiguousScreenNameError as err:
            raise ServiceValidationError(str(err)) from err
        if screen is None:
            raise ServiceValidationError(
                f"No stored screen with id or name {key!r} on this frame"
            )
    else:
        screen = screen_from_dict(call.data[ATTR_SCREEN])
    result = await async_show_screen(
        hass, entry, screen, preview_only=call.data[ATTR_PREVIEW_ONLY]
    )
    return result if call.return_response else None


SEND_SCENE_SCHEMA = vol.Schema({vol.Required(ATTR_SCENE_NAME): cv.string})


async def _async_handle_send_scene(call: ServiceCall) -> None:
    """Handle ``fraimic.send_scene``: activate a scene by (case-insensitive) name."""
    manager = get_scene_manager(call.hass)
    if manager is None:
        raise ServiceValidationError(ERR_NO_FRAIMIC_FRAME)
    scene = manager.find_by_name(call.data[ATTR_SCENE_NAME])
    results = await manager.async_send(scene.scene_id)
    failed = {k: r["error"] for k, r in results.items() if not r["ok"]}
    if failed:
        _LOGGER.warning("Scene %s partially failed: %s", scene.name, failed)


async def _async_handle_show_online_image(call: ServiceCall) -> ServiceResponse:
    """Handle ``fraimic.show_online_image``: fetch + display one online image."""
    hass = call.hass
    entry = _resolve_entry(hass, call)
    screen = screen_from_dict(
        SCREEN_SCHEMA(
            {
                "name": "Online image",
                "kind": "picture",
                "provider": call.data[ATTR_PROVIDER],
                **(
                    {"query": call.data[ATTR_QUERY]}
                    if call.data.get(ATTR_QUERY)
                    else {}
                ),
                "caption": call.data[ATTR_CAPTION],
            }
        )
    )
    result = await async_show_screen(
        hass, entry, screen, preview_only=call.data[ATTR_PREVIEW_ONLY]
    )
    if not call.return_response:
        return None
    art = result.pop("art", None) or {}
    return {
        **result,
        "provider": art.get("provider"),
        "title": art.get("title"),
        "artist": art.get("artist"),
        "attribution": art.get("attribution"),
    }


async def async_convert_for_entry(
    hass,
    entry,
    raw: bytes,
    overrides: dict | None = None,
    *,
    preprocess: bool = True,
    cache_id: str | None = None,
) -> tuple[bytes, bytes | None, str]:
    """Convert ``raw`` image bytes for ``entry``'s frame, without uploading.

    Each processing param resolves as: explicit ``overrides`` value > per-frame
    option > global default. Returns ``(bin_data, preview_png, used_mode)``.
    ``preprocess=False`` skips photo enhancement (autocontrast/tone/...) for
    sources that are already final panel content — rendered dashboard screens.
    """
    overrides = overrides or {}
    options = entry.options

    width = entry.data.get(CONF_WIDTH, DEFAULT_WIDTH)
    height = entry.data.get(CONF_HEIGHT, DEFAULT_HEIGHT)
    if height % 4:
        raise HomeAssistantError(
            f"Frame resolution {width}x{height} has a height that is not divisible by 4"
        )
    # Guard before the (memory-heavy) conversion so an absurd custom resolution
    # can't OOM Home Assistant; the frame would reject it post-conversion anyway.
    if width * height // 2 > MAX_BIN_SIZE:
        raise HomeAssistantError(
            f"Frame resolution {width}x{height} is too large to render"
        )
    fit = overrides.get(ATTR_FIT, options.get(ATTR_FIT, FIT_COVER))
    saturation = overrides.get(
        ATTR_SATURATION, options.get(ATTR_SATURATION, DEFAULT_SATURATION)
    )
    contrast = overrides.get(
        ATTR_CONTRAST, options.get(ATTR_CONTRAST, DEFAULT_CONTRAST)
    )
    sharpen = overrides.get(ATTR_SHARPEN, options.get(ATTR_SHARPEN, DEFAULT_SHARPEN))
    tone = overrides.get(ATTR_TONE, options.get(ATTR_TONE, DEFAULT_TONE))
    if (tone_name := overrides.get("tone_name")) in PLAYLIST_TONE_VALUES:
        tone = PLAYLIST_TONE_VALUES[tone_name]
    crop = overrides.get("crop", options.get("crop"))
    # Per-frame base rotation (how the frame is mounted) + any per-call rotate.
    base_rotation = options.get(CONF_ROTATION, DEFAULT_ROTATION)
    rotate = (base_rotation + overrides.get(ATTR_ROTATE, 0)) % 360
    # The buffer is native-orientation; the preview is rotated back by the mount
    # rotation so the dashboard shows what you actually see on the wall.
    preview_rotate = (-base_rotation) % 360

    requested_mode = _resolve_mode(overrides, options)
    async def _create() -> tuple[bytes, bytes | None, str]:
        try:
            return await hass.async_add_executor_job(
                _convert,
                raw,
                width,
                height,
                fit,
                rotate,
                requested_mode,
                saturation,
                contrast,
                sharpen,
                tone,
                preview_rotate,
                crop,
                preprocess,
            )
        except Exception as err:  # noqa: BLE001 - Pillow decoder errors vary
            raise HomeAssistantError(f"Could not convert the image: {err}") from err

    rendered = None
    if cache_id:
        from .artwork_cache import get_artwork_cache, raw_digest
        from .library_model import render_cache_key

        if artwork_cache := get_artwork_cache(hass):
            cache_params = {
                "width": width,
                "height": height,
                "fit": fit,
                "rotate": rotate,
                "preview_rotate": preview_rotate,
                "mode": requested_mode,
                "saturation": saturation,
                "contrast": contrast,
                "sharpen": sharpen,
                "tone": tone,
                "crop": crop,
                "preprocess": preprocess,
            }
            rendered = await artwork_cache.async_get_or_create_render(
                cache_id,
                raw_digest(raw),
                render_cache_key(cache_params),
                entry,
                _create,
                resolution=(width, height),
            )
    if rendered is None:
        rendered = await _create()
    bin_data, preview_png, used_mode = rendered

    if requested_mode == MODE_AUTO:
        _LOGGER.info("Fraimic auto-selected dither mode '%s' for this image", used_mode)
    return bin_data, preview_png, used_mode


async def async_render_and_upload(
    hass,
    entry,
    raw: bytes,
    overrides: dict | None = None,
    *,
    preprocess: bool = True,
    skip_if_hash: str | None = None,
    hold_playlist: bool = True,
    queue_if_asleep: bool = False,
    title: str | None = None,
    trigger: str = TRIGGER_MANUAL,
    rendered: tuple[bytes, bytes | None, str] | None = None,
    cache_id: str | None = None,
    overlay_refresh: bool = False,
    overlay_inherit: bool = True,
    overlay_art: dict | None = None,
    art_source: dict | None = None,
    upload_lock_held: bool = False,
) -> dict:
    """Convert ``raw`` image bytes and upload them to ``entry``'s frame.

    Shared by the ``upload_image`` service, the media_player ``play_media``
    path, and screen rendering. Returns
    ``{"mode", "content_hash", "uploaded", "queued"}``.

    ``skip_if_hash``: when the freshly packed ``.bin``'s SHA-256 equals this,
    the frame is not touched (``uploaded: False``) — content is identical and
    an upload would only burn a ~30 s e-ink refresh and battery.
    ``hold_playlist``: manual uploads pause the playlist scheduler for one
    interval; the scheduler's own uploads pass False.
    ``queue_if_asleep``: user-initiated sends queue for the frame's next wake
    instead of failing when it is unreachable (see ``send_queue``); periodic
    senders (playlist, camera loop) must NOT set this — they produce fresh
    content on the next cycle anyway. ``title`` labels the send in the
    ``send_status`` sensor.
    ``rendered`` supplies an existing cached conversion for library pictures.
    ``cache_id`` enables the persistent cache for a fixed online picture.
    ``art_source`` is the slide source kept with a cloud preview so the
    player can still reference the picture in the gallery.
    """
    runtime = entry.runtime_data
    width = entry.data.get(CONF_WIDTH, DEFAULT_WIDTH)
    height = entry.data.get(CONF_HEIGHT, DEFAULT_HEIGHT)
    if height % 4:
        raise HomeAssistantError(
            f"Frame resolution {width}x{height} has a height that is not divisible by 4"
        )
    if width * height // 2 > MAX_BIN_SIZE:
        raise HomeAssistantError(
            f"Frame resolution {width}x{height} is too large to render"
        )
    scheduler = begin_external_upload(entry) if hold_playlist else None
    power_token = runtime.power.begin(trigger)
    # Sends that queue behind a render collapse to the newest requested one.
    # Only user-initiated sends replace others: an automatic send can still
    # be refused by the power policy, and the power manager already coalesces
    # those among themselves. An overlay refresh redraws the accepted base.
    if not overlay_refresh and trigger not in AUTOMATIC_TRIGGERS:
        runtime.send_seq += 1
    send_seq = runtime.send_seq
    uploaded = False
    sending_preview = None
    overlay_controller = getattr(runtime, "temporary_overlays", None)
    overlay_source = None
    overlay_signature = ""
    overlay_count = 0

    async def accept_overlay(content_hash):
        if overlay_controller is not None and overlay_source is not None:
            await overlay_controller.async_accept(
                overlay_source, overlay_art, title, overlay_inherit,
                overlay_signature, content_hash,
                via_cloud=use_cloud, source=art_source,
            )
            runtime.last_overlay_count = overlay_count

    try:
        async with (nullcontext() if upload_lock_held else runtime.upload_lock):
            if overlay_refresh:
                if overlay_controller is None or overlay_controller.base is None:
                    raise HomeAssistantError("The clean artwork is unavailable")
                rendered = overlay_controller.base
                overlay_art = overlay_controller.art
                art_source = overlay_controller.source
                overlay_inherit = overlay_controller.inherit
                title = overlay_controller.title
            if rendered is None:
                rendered = await async_convert_for_entry(
                    hass,
                    entry,
                    raw,
                    overrides,
                    preprocess=preprocess,
                    cache_id=cache_id,
                )
            overlay_source = rendered if overlay_controller is not None else None
            # Preserve one-shot artwork if an overlay changes while rendering or
            # probing transport. Only retry composition, never a frame upload.
            for _attempt in range(3):
                if overlay_source is not None:
                    rendered, overlay_signature, overlay_count = await overlay_controller.async_compose(
                        overlay_source, overlay_art, overlay_inherit, overlay_refresh,
                    )
                bin_data, preview_png, used_mode = rendered
                if len(bin_data) > MAX_BIN_SIZE:
                    raise HomeAssistantError(
                        f"Rendered frame buffer exceeds {MAX_BIN_SIZE} bytes"
                    )
                content_hash = hashlib.sha256(bin_data).hexdigest()

                def deferred_result(skip_reason=None):
                    result = {
                        "mode": used_mode,
                        "content_hash": content_hash,
                        "uploaded": False,
                        "queued": False,
                        "preview_png": preview_png,
                        "displayed": False,
                        "deferred": True,
                    }
                    if skip_reason is not None:
                        result["skip_reason"] = skip_reason
                    return result

                if (
                    overlay_source is not None
                    and overlay_controller.signature(overlay_inherit, overlay_refresh) != overlay_signature
                ):
                    if overlay_refresh:
                        return deferred_result()
                    continue
                cloud = getattr(runtime, "cloud", None)
                if (
                    overlay_refresh and cloud is not None
                    and overlay_controller.submitted_via_cloud
                    and content_hash == overlay_controller.submitted_hash
                ):
                    # Re-editing an unchanged cloud album restarts its wake timer.
                    # Acceptance is still not evidence of a physical redraw.
                    use_cloud = True
                    await accept_overlay(content_hash)
                    return {"uploaded": False, "displayed": False, "unchanged": True,
                            "cloud_queued": cloud.has_image, "skip_reason": SKIP_DUPLICATE}
                use_cloud = await async_use_cloud(entry)
                if (
                    overlay_source is not None
                    and overlay_controller.signature(overlay_inherit, overlay_refresh) != overlay_signature
                ):
                    if overlay_refresh:
                        return deferred_result()
                    continue
                break
            else:
                raise HomeAssistantError("Overlays kept changing while rendering; retry the artwork send")
            if overlay_refresh:
                if use_cloud and overlay_controller.active:
                    deadline = cloud.delivery_deadline
                    if cloud.has_image and deadline is not None and time.time() < deadline:
                        # Coalesce updates while a cloud delivery is pending.
                        # Replacing it every minute would postpone wake forever.
                        return deferred_result("cloud_pending")
                    if time.time() + cloud.wake_interval >= overlay_controller.expires_at:
                        return deferred_result("overlay_expires_before_wake")
            # A transport probe or rasterisation can outlive the data snapshot.
            # Never queue a brief that will already be stale at the next wake.
            snapshot_deadline = getattr(
                overlay_controller,
                "candidate_valid_until",
                getattr(overlay_controller, "composed_valid_until", None),
            )

            def use_clean_artwork():
                nonlocal bin_data, preview_png, used_mode, content_hash
                nonlocal overlay_signature, overlay_count, snapshot_deadline, sending_preview
                # One-shot sends must survive a brief that cannot arrive fresh.
                # Retain this source and leave its overlays dirty for refresh.
                bin_data, preview_png, used_mode = overlay_source
                content_hash = hashlib.sha256(bin_data).hexdigest()
                overlay_signature, overlay_count = "", 0
                snapshot_deadline = None
                overlay_controller.candidate_valid_until = None
                if sending_preview is not None:
                    sending_preview = (preview_png, title or "Artwork")
                    runtime.sending_preview = sending_preview

            backend = getattr(runtime, "backend", None)
            if snapshot_deadline is not None:
                now = time.time()
                if backend is not None:
                    wake = backend.next_wake
                    if wake is None or wake <= now:
                        playback = runtime.scheduler
                        interval = playback.queue.interval if playback is not None and playback.enabled else 86400
                        wake = now + max(60, interval)
                    arrival = wake + CLOUD_WAKE_WINDOW
                else:
                    arrival = now + (
                        cloud.wake_interval + CLOUD_WAKE_WINDOW
                        if use_cloud else LOCAL_REDRAW_SECONDS
                    )
                if arrival >= snapshot_deadline:
                    if overlay_refresh:
                        return deferred_result("briefing_expires_before_delivery")
                    use_clean_artwork()
            if (
                overlay_refresh
                and trigger == TRIGGER_OVERLAY
                and overlay_controller.composed_valid_until is not None
                and (
                    not overlay_controller.active
                    or overlay_controller.composed_valid_until <= time.time()
                )
                and getattr(
                    overlay_controller, "candidate_briefing_valid_until", snapshot_deadline
                ) is None
            ):
                # Only restoration of an accepted temporary composition may
                # bypass low-battery protection. Decide under the upload lock.
                trigger = TRIGGER_OVERLAY_RESTORE
            if backend is not None:
                from .backend_errors import BackendBusy
                from .power import SKIP_LOW_BATTERY

                # Local pull delivery owns sleep and wake timing. Preserve the
                # coalescing and low-battery gates, without LAN cooldowns.
                # A prior LAN hash cannot suppress these gates for a new pull.
                content_hash = hashlib.sha256(bin_data).hexdigest()
                reason = runtime.power.skip_reason(
                    content_hash, trigger, power_token, runtime.coordinator.data,
                    deduplicate=False,
                )
                queued = False
                if runtime.send_seq != send_seq:
                    return deferred_result(SKIP_COALESCED)
                if reason not in {SKIP_LOW_BATTERY, SKIP_COALESCED}:
                    try:
                        await backend.async_deliver(
                            bin_data, expires_at=snapshot_deadline, title=title,
                            preview_png=preview_png, source=art_source,
                        )
                    except BackendBusy as err:
                        if queue_if_asleep:
                            raise ServiceValidationError(
                                "The local backend is busy. Send the image again shortly."
                            ) from err
                        reason = "backend_busy"
                    else:
                        queued, reason = True, None
                        await accept_overlay(content_hash)
                return {
                    "mode": used_mode, "content_hash": content_hash,
                    "uploaded": False, "displayed": False,
                    "queued": queued, "backend_queued": queued,
                    "skip_reason": reason, "preview_png": preview_png,
                }
            hybrid = (
                entry.options.get(CONF_DELIVERY_MODE) == DELIVERY_HYBRID
                and getattr(runtime, "cloud", None) is not None
            )
            if (
                not use_cloud
                and not hybrid
                and skip_if_hash is not None
                and content_hash == skip_if_hash
            ):
                reason = SKIP_DUPLICATE
            elif use_cloud:
                # The frame wakes for every album slot regardless, so the
                # LAN redraw budget does not apply to cloud delivery.
                reason = None
            else:
                reason = runtime.power.skip_reason(
                    content_hash,
                    trigger,
                    power_token,
                    runtime.coordinator.data,
                )
            if hybrid and queue_if_asleep and reason in DEFER_REASONS:
                # One-shot occurrences are already marked fired. Preserve them
                # in the cloud schedule when the LAN power policy defers them.
                use_cloud = True
                reason = None
                if (
                    snapshot_deadline is not None
                    and time.time() + cloud.wake_interval + CLOUD_WAKE_WINDOW
                    >= snapshot_deadline
                ):
                    if overlay_refresh:
                        return deferred_result("briefing_expires_before_delivery")
                    use_clean_artwork()
            if reason is not None:
                if preview_png:
                    if reason == SKIP_DUPLICATE:
                        # The packed content is already on the frame, but the
                        # browser may still be showing the previous player
                        # artwork URL. Use the shared setter so its version is
                        # advanced just like a real upload.
                        runtime.set_displayed_preview(preview_png, used_mode)
                    else:
                        runtime.last_preview = preview_png
                        if runtime.preview_image is not None:
                            runtime.preview_image.set_preview(preview_png, used_mode)
                queue = runtime.send_queue if queue_if_asleep and not hybrid else None
                queued = False
                if reason in DEFER_REASONS and queue is not None:
                    await queue.async_queue_deferred(
                        bin_data,
                        preview_png,
                        used_mode,
                        title or "image",
                        content_hash,
                        trigger,
                    )
                    queued = True
                if queued or reason == SKIP_DUPLICATE:
                    await accept_overlay(content_hash)
                return {
                    "mode": used_mode,
                    "content_hash": content_hash,
                    "uploaded": False,
                    "queued": queued,
                    "preview_png": preview_png,
                    "skip_reason": reason,
                    "displayed": reason == SKIP_DUPLICATE,
                }

            if not use_cloud:
                # A LAN upload during the previous render overwrites the bytes
                # still being drawn. Wait it out; a newer send that arrived
                # meanwhile replaces this one.
                await runtime.client.wait_for_render()
                if runtime.send_seq != send_seq or runtime.power.superseded(
                    power_token, trigger
                ):
                    return deferred_result(SKIP_COALESCED)
                # The wait can outlast a temporary composition.
                if (
                    snapshot_deadline is not None
                    and time.time() + LOCAL_REDRAW_SECONDS >= snapshot_deadline
                ):
                    if overlay_refresh:
                        return deferred_result("briefing_expired")
                    use_clean_artwork()
            if preview_png:
                sending_preview = (preview_png, title or "Artwork")
                runtime.sending_preview = sending_preview
            queued = False
            queue = (
                runtime.send_queue
                if queue_if_asleep and not use_cloud and not hybrid
                else None
            )
            if use_cloud:
                await async_deliver_cloud(
                    entry, bin_data, title=title or "image",
                    preview_png=preview_png, source=art_source,
                )
                # Album acceptance schedules a future wake; it does not confirm
                # a redraw. Keep the last known display and its power accounting.
                queued = True
            elif queue is not None:
                try:
                    uploaded = await queue.async_upload_or_queue(
                        bin_data,
                        preview_png,
                        used_mode,
                        title or "image",
                        content_hash,
                        trigger,
                    )
                except FraimicError as err:
                    raise HomeAssistantError(
                        f"Could not upload to the frame: {err}"
                    ) from err
                queued = not uploaded
            else:
                await async_prepare_local_delivery(entry)
                if (
                    snapshot_deadline is not None
                    and time.time() + LOCAL_REDRAW_SECONDS >= snapshot_deadline
                ):
                    if overlay_refresh:
                        return deferred_result("briefing_expired")
                    use_clean_artwork()
                try:
                    await runtime.client.upload_image(bin_data)
                except FraimicTimeoutError:
                    # The firmware can hold the response open for the entire
                    # redraw after accepting the image. Treat that ambiguous
                    # outcome as accepted so no caller retries a visible,
                    # battery-expensive refresh.
                    uploaded = True
                except FraimicConnectionError as err:
                    raise FrameUploadError(
                        f"Could not upload to the frame: {err}"
                    ) from err
                except FraimicError as err:
                    raise HomeAssistantError(
                        f"Could not upload to the frame: {err}"
                    ) from err
                else:
                    uploaded = True

            if uploaded and preview_png:
                runtime.set_displayed_preview(preview_png, used_mode)

            if uploaded:
                cloud = getattr(runtime, "cloud", None)
                if cloud is not None and getattr(cloud, "preview_png", None):
                    await cloud.async_clear_preview()
                await runtime.power.async_record_upload(content_hash, trigger)
                if not use_cloud:
                    runtime.power.schedule_sleep()
            if uploaded or queued:
                await accept_overlay(content_hash)
                if overlay_refresh:
                    queue = getattr(runtime, "send_queue", None)
                    if queue is not None and queue.pending is not None:
                        await queue.async_discard(
                            delivered=True, upload_lock_held=True
                        )
    finally:
        if getattr(runtime, "sending_preview", None) is sending_preview:
            runtime.sending_preview = None
        runtime.power.finish(power_token)
        finish_external_upload(scheduler, uploaded=uploaded)

    return {
        "mode": used_mode,
        "content_hash": content_hash,
        "uploaded": uploaded,
        "queued": queued,
        "cloud_queued": use_cloud and queued,
        "preview_png": preview_png,
        "displayed": uploaded,
    }


async def async_deliver_cloud(
    entry,
    bin_data: bytes,
    *,
    title: str,
    preview_png: bytes | None = None,
    source: dict | None = None,
) -> None:
    """Share cloud acceptance handling with already-rendered library/scene sends."""
    runtime = entry.runtime_data
    try:
        await runtime.cloud.async_deliver(
            bin_data, title=title, preview_png=preview_png, source=source
        )
    except FraimicCloudError as err:
        raise CloudDeliveryError(f"Could not deliver to the Fraimic cloud: {err}") from err
    if entry.options.get(CONF_DELIVERY_MODE) == DELIVERY_HYBRID:
        await runtime.power.async_invalidate_display()
    if runtime.scheduler is not None:
        await runtime.scheduler.async_cloud_delivery_accepted()


async def async_prepare_local_delivery(entry: FraimicConfigEntry) -> None:
    """Prevent an older pending cloud image from following a Hybrid LAN send."""
    cloud = getattr(entry.runtime_data, "cloud", None)
    if cloud is not None and entry.options.get(CONF_DELIVERY_MODE) == DELIVERY_HYBRID:
        try:
            await cloud.async_cancel_delivery()
        except FraimicCloudError as err:
            raise CloudDeliveryError(
                f"Could not cancel the previous cloud delivery: {err}"
            ) from err


def _convert(
    raw: bytes,
    width: int,
    height: int,
    fit: str,
    rotate: int,
    mode: str,
    saturation: float,
    contrast: float,
    sharpen: float,
    tone: float,
    preview_rotate: int,
    crop: tuple[float, float, float, float] | None,
    preprocess: bool = True,
) -> tuple[bytes, bytes | None, str]:
    return convert_image(
        raw,
        width=width,
        height=height,
        fit=fit,
        rotate=rotate,
        preview_rotate=preview_rotate,
        mode=mode,
        saturation=saturation,
        contrast=contrast,
        sharpen=sharpen,
        tone=tone,
        crop=crop,
        preprocess=preprocess,
    )
