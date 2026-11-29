"""Config flow for the Fraimic E-Ink Canvas integration."""

from __future__ import annotations

import ipaddress
import json
import logging
import secrets
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.typing import DiscoveryInfoType
from homeassistant.util import slugify

from .api import FraimicClient, FraimicError, normalize_host
from .cloud import FraimicCloudAuthError, FraimicCloudClient, FraimicCloudError
from .const import (
    ARTWORK_CACHE_MODES,
    ATTR_CONTRAST,
    ATTR_FIT,
    ATTR_MODE,
    ATTR_SATURATION,
    ATTR_SHARPEN,
    ATTR_TONE,
    CONF_CAMERA_INTERVAL,
    CONF_AUTO_SLEEP,
    CONF_CLOUD_DEVICE_ID,
    CONF_CLOUD_EMAIL,
    CONF_CLOUD_PASSWORD,
    CONF_DELIVERY_MODE,
    DEFAULT_DELIVERY_MODE,
    DELIVERY_CLOUD,
    DELIVERY_BACKEND,
    DELIVERY_HYBRID,
    DELIVERY_MODES,
    CONF_ARTWORK_CACHE,
    CONF_ARTWORK_CACHE_MAX_MB,
    CONF_DEFAULT_PROVIDER,
    CONF_FRAME_MODEL,
    CONF_HEIGHT,
    CONF_NASA_API_KEY,
    CONF_NETWORK_SCAN,
    CONF_PEXELS_KEY,
    CONF_PLAYLIST_PREFETCH,
    CONF_ROTATION,
    CONF_POWER_MODE,
    CONF_LIVELINESS_CHECK,
    CONF_LIVELINESS_INTERVAL,
    CONF_LIVELINESS_ONLINE_INTERVAL,
    CONF_SCAN_INTERVAL,
    CONF_SMITHSONIAN_KEY,
    CONF_UNSPLASH_KEY,
    CONF_WIDTH,
    DEFAULT_CAMERA_INTERVAL,
    DEFAULT_AUTO_SLEEP,
    DEFAULT_ARTWORK_CACHE,
    DEFAULT_ARTWORK_CACHE_MAX_MB,
    DEFAULT_CONTRAST,
    DEFAULT_HOST,
    DEFAULT_NETWORK_SCAN,
    DEFAULT_ROTATION,
    DEFAULT_PLAYLIST_PREFETCH,
    DEFAULT_POWER_MODE,
    DEFAULT_SATURATION,
    DEFAULT_LIVELINESS_CHECK,
    DEFAULT_LIVELINESS_INTERVAL,
    DEFAULT_LIVELINESS_ONLINE_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SHARPEN,
    DEFAULT_TONE,
    DITHER_MODES,
    DOMAIN,
    FIT_COVER,
    FIT_MODES,
    FRAME_MODELS,
    MAX_BIN_SIZE,
    MAX_ARTWORK_CACHE_MAX_MB,
    MAX_PLAYLIST_PREFETCH,
    MIN_CAMERA_INTERVAL,
    MIN_ARTWORK_CACHE_MAX_MB,
    LIVELINESS_CHECKS,
    MIN_LIVELINESS_INTERVAL,
    MIN_SCAN_INTERVAL,
    MODE_AUTO,
    MODEL_CUSTOM,
    PROVIDER_KEYS,
    PROVIDER_SHUFFLE,
    POWER_MODES,
    canonical_frame_resolution,
    frame_bin_size,
    rotation_choices,
)
from .coordinator import normalize_info
from .backend_errors import BackendUnauthorized, BackendUnavailable
from .frame_name import frame_display_name
from .local_backend import (
    BACKEND_OPTIONS, CONF_BACKEND_TOKEN, CONF_BACKEND_URL, async_bridge_request,
    validate_backend_url,
)
from .providers import PROVIDERS

_LOGGER = logging.getLogger(__name__)


def _stable_host(host: str, info: dict[str, Any]) -> str:
    """Store the frame's own IP instead of an mDNS name.

    Every stock frame claims ``fraimic.local`` (later ones become
    ``fraimic-2.local`` and so on, by boot order), so these names don't
    identify a frame, and IP-change rediscovery only runs for IP hosts.
    """
    name = host.lower().rstrip(".")
    if name != "fraimic" and not name.endswith(".local"):
        # An IP, an explicit port, or a DNS name the user chose to keep.
        return host
    try:
        return str(ipaddress.IPv4Address((info.get("wifi") or {}).get("ip")))
    except ValueError:
        return host


async def _async_probe(hass, host: str) -> dict[str, Any] | None:
    """Return the frame's normalized info, or ``None`` if unreachable."""
    client = FraimicClient(host, async_get_clientsession(hass))
    try:
        return normalize_info(await client.get_info())
    except FraimicError as err:
        _LOGGER.debug("Probe failed for %s: %s", host, err)
        return None


class FraimicConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the UI config flow for Fraimic."""

    VERSION = 3

    def __init__(self) -> None:
        self._host: str | None = None
        self._info: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual setup initiated by the user."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            info = await _async_probe(self.hass, host)
            if info is None:
                errors["base"] = "cannot_connect"
            else:
                host = _stable_host(host, info)
                await self._async_set_unique_id(host, info)
                self._host = host
                self._info = info
                return await self._async_resolution_or_create()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST, default=DEFAULT_HOST): str}
            ),
            errors=errors,
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a frame discovered via mDNS/zeroconf.

        Stock firmware (0.2.28/0.2.29) registers only a hostname and no
        service, so the manifest matcher never fires today. Kept for
        firmware that advertises ``_http._tcp``; DHCP and the subnet sweep
        find stock frames.
        """
        host = normalize_host(discovery_info.host or str(discovery_info.ip_address))
        info = await _async_probe(self.hass, host)
        if info is None:
            return self.async_abort(reason="cannot_connect")

        await self._async_set_unique_id(host, info, updates={CONF_HOST: host})
        self._host = host
        self._info = info
        self.context["title_placeholders"] = {"name": _title(host)}
        return await self._async_resolution_or_create()

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a frame discovered via its DHCP lease (Fraimic MAC OUIs).

        Also self-heals an existing entry: if the device_key matches a
        configured frame, the stored host is rewritten to the new lease IP.
        """
        host = discovery_info.ip
        info = await _async_probe(self.hass, host)
        if info is None:
            return self.async_abort(reason="cannot_connect")

        await self._async_set_unique_id(host, info, updates={CONF_HOST: host})
        self._host = host
        self._info = info
        self.context["title_placeholders"] = {"name": _title(host)}
        return await self._async_resolution_or_create()

    async def async_step_integration_discovery(
        self, discovery_info: DiscoveryInfoType
    ) -> ConfigFlowResult:
        """Handle a frame found by the periodic subnet sweep (discovery.py)."""
        host = discovery_info[CONF_HOST]
        info = await _async_probe(self.hass, host)
        if info is None:
            return self.async_abort(reason="cannot_connect")
        if info.get("device_key") != discovery_info.get("device_key"):
            return self.async_abort(reason="discovery_changed")

        await self._async_set_unique_id(host, info, updates={CONF_HOST: host})
        self._host = host
        self._info = info
        self.context["title_placeholders"] = {"name": _title(host)}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before adding a swept frame; it may not be meant for this HA."""
        if user_input is not None:
            # The address may have passed to another frame while the form was
            # open. An unreachable frame is most likely asleep; keep the scan.
            if self._host is not None and (
                info := await _async_probe(self.hass, self._host)
            ) is not None:
                if info.get("device_key") != self.unique_id:
                    return self.async_abort(reason="discovery_changed")
                self._info = info
            return await self._async_resolution_or_create()
        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders={"host": self._host or ""},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the host of an existing entry without removing it."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            info = await _async_probe(self.hass, host)
            if info is None:
                errors["base"] = "cannot_connect"
            else:
                host = _stable_host(host, info)
                probed = info.get("device_key") or info.get("device_id")
                old_host = str(entry.data.get(CONF_HOST, "")).lower()
                if probed and entry.unique_id not in (None, "", old_host, str(probed)):
                    # The probed frame is a different physical device than the
                    # one this entry represents.
                    return self.async_abort(reason="not_same_device")
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=str(probed) if probed else entry.unique_id,
                    data_updates={CONF_HOST: host},
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_HOST, default=entry.data.get(CONF_HOST, DEFAULT_HOST)
                    ): str
                }
            ),
            errors=errors,
        )

    async def _async_resolution_or_create(self) -> ConfigFlowResult:
        """Auto-create the entry if the frame's resolution can be detected,
        otherwise fall back to asking the user."""
        detected = _detect_resolution(self._info)
        if detected is not None:
            width, height = detected
            return self.async_create_entry(
                title=_title(self._host or ""),
                data={CONF_HOST: self._host, CONF_WIDTH: width, CONF_HEIGHT: height},
            )
        return await self.async_step_resolution()

    async def async_step_resolution(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which Fraimic model this frame is (no silent size default).

        Reached only when the resolution can't be auto-detected. The user must
        pick Standard / Large, or Custom and supply width + height.
        """
        assert self._host is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            model = user_input[CONF_FRAME_MODEL]
            if model in FRAME_MODELS:
                width, height = FRAME_MODELS[model]
                return self.async_create_entry(
                    title=_title(self._host),
                    data={CONF_HOST: self._host, CONF_WIDTH: width, CONF_HEIGHT: height},
                )
            width = user_input.get(CONF_WIDTH)
            height = user_input.get(CONF_HEIGHT)
            if not width or not height:
                errors["base"] = "custom_resolution_required"
            else:
                width, height = canonical_frame_resolution(width, height)
                if height % 4:
                    # The native layout packs two vertically-adjacent pixels per
                    # byte within each half-panel, so height must divide by 4.
                    errors["base"] = "odd_resolution"
                elif frame_bin_size(width, height) > MAX_BIN_SIZE:
                    # Buffer would be too big to render/upload — reject up front.
                    errors["base"] = "resolution_too_large"
                else:
                    return self.async_create_entry(
                        title=_title(self._host),
                        data={
                            CONF_HOST: self._host,
                            CONF_WIDTH: width,
                            CONF_HEIGHT: height,
                        },
                    )

        return self.async_show_form(
            step_id="resolution",
            data_schema=vol.Schema(
                {
                    # No default — force an explicit choice so a frame is never
                    # silently given the wrong size.
                    vol.Required(CONF_FRAME_MODEL): vol.In([*FRAME_MODELS, MODEL_CUSTOM]),
                    vol.Optional(CONF_WIDTH): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=8192)
                    ),
                    vol.Optional(CONF_HEIGHT): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=8192)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"host": self._host},
        )

    async def _async_set_unique_id(
        self, host: str, info: dict[str, Any], updates: dict | None = None
    ) -> None:
        """Use the frame's stable id as the unique id when available, else the host.

        ``device_key`` is the frame's stable per-device identifier (it also
        authenticates the frame against the Fraimic cloud), so re-adding a
        frame whose IP changed updates the stored host in place instead of
        creating a duplicate entry.
        """
        unique = info.get("device_key") or info.get("device_id") or host.lower()
        await self.async_set_unique_id(str(unique))
        self._abort_if_unique_id_configured(updates=updates or {CONF_HOST: host})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> FraimicOptionsFlow:
        """Return the options flow handler."""
        return FraimicOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Dashboard screens are managed as subentries of a frame."""
        from .screens import SUBENTRY_TYPE_SCREEN
        from .subentry_flow import ScreenSubentryFlowHandler

        return {SUBENTRY_TYPE_SCREEN: ScreenSubentryFlowHandler}


class FraimicOptionsFlow(OptionsFlow):
    """Handle the Fraimic options (poll interval, base rotation)."""

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}
        self._devices: list[dict[str, Any]] = []
        # Generated once per flow so a re-shown form keeps the same token.
        self._backend_token: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            provider_key = user_input.get(CONF_DEFAULT_PROVIDER)
            provider = PROVIDERS.get(provider_key)
            if (
                provider is not None
                and provider.requires_key
                and not user_input.get(provider.key_option or "")
            ):
                errors[CONF_DEFAULT_PROVIDER] = "provider_key_required"
            camera_interval = user_input.get(CONF_CAMERA_INTERVAL, 0)
            if 0 < camera_interval < MIN_CAMERA_INTERVAL:
                errors[CONF_CAMERA_INTERVAL] = "camera_interval_too_low"
            if not errors:
                # Carry the account over unless the user is about to re-enter it.
                merged = {
                    key: self.config_entry.options[key]
                    for key in (CONF_CLOUD_EMAIL, CONF_CLOUD_PASSWORD, CONF_CLOUD_DEVICE_ID, *BACKEND_OPTIONS)
                    if key in self.config_entry.options
                }
                merged.update(user_input)
                merged[CONF_ROTATION] = int(user_input[CONF_ROTATION])
                if user_input.get(CONF_DELIVERY_MODE) in (DELIVERY_CLOUD, DELIVERY_HYBRID):
                    self._pending = merged
                    return await self.async_step_cloud()
                if user_input.get(CONF_DELIVERY_MODE) == DELIVERY_BACKEND:
                    self._pending = merged
                    return await self.async_step_backend()
                return self.async_create_entry(title="", data=merged)

        o = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DELIVERY_MODE,
                        default=o.get(CONF_DELIVERY_MODE, DEFAULT_DELIVERY_MODE),
                    ): vol.In({mode: mode.title() for mode in DELIVERY_MODES}),
                    vol.Required(
                        CONF_POWER_MODE,
                        default=o.get(CONF_POWER_MODE, DEFAULT_POWER_MODE),
                    ): vol.In(POWER_MODES),
                    vol.Required(
                        CONF_AUTO_SLEEP,
                        default=o.get(CONF_AUTO_SLEEP, DEFAULT_AUTO_SLEEP),
                    ): bool,
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=o.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)),
                    vol.Required(
                        CONF_LIVELINESS_CHECK,
                        default=o.get(CONF_LIVELINESS_CHECK, DEFAULT_LIVELINESS_CHECK),
                    ): vol.In(LIVELINESS_CHECKS),
                    vol.Required(
                        CONF_LIVELINESS_INTERVAL,
                        default=o.get(
                            CONF_LIVELINESS_INTERVAL, DEFAULT_LIVELINESS_INTERVAL
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=MIN_LIVELINESS_INTERVAL)),
                    vol.Required(
                        CONF_LIVELINESS_ONLINE_INTERVAL,
                        default=o.get(
                            CONF_LIVELINESS_ONLINE_INTERVAL,
                            DEFAULT_LIVELINESS_ONLINE_INTERVAL,
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=MIN_LIVELINESS_INTERVAL)),
                    vol.Required(
                        CONF_NETWORK_SCAN,
                        default=o.get(CONF_NETWORK_SCAN, DEFAULT_NETWORK_SCAN),
                    ): bool,
                    vol.Required(
                        CONF_ROTATION,
                        default=str(o.get(CONF_ROTATION, DEFAULT_ROTATION)),
                    ): vol.In(
                        rotation_choices(
                            self.config_entry.data[CONF_WIDTH],
                            self.config_entry.data[CONF_HEIGHT],
                        )
                    ),
                    # How often a "playing" camera re-snapshots onto the frame.
                    # 0 disables the loop (snapshot once). Each update is a full
                    # E-Ink refresh, so a slow floor keeps battery/panel sane.
                    # The 0-or->=MIN rule is enforced in the handler above:
                    # vol.Any is not serializable for the frontend form.
                    vol.Required(
                        CONF_CAMERA_INTERVAL,
                        default=o.get(CONF_CAMERA_INTERVAL, DEFAULT_CAMERA_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0)),
                    vol.Required(
                        CONF_ARTWORK_CACHE,
                        default=o.get(CONF_ARTWORK_CACHE, DEFAULT_ARTWORK_CACHE),
                    ): vol.In(ARTWORK_CACHE_MODES),
                    vol.Required(
                        CONF_ARTWORK_CACHE_MAX_MB,
                        default=o.get(
                            CONF_ARTWORK_CACHE_MAX_MB,
                            DEFAULT_ARTWORK_CACHE_MAX_MB,
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_ARTWORK_CACHE_MAX_MB,
                            max=MAX_ARTWORK_CACHE_MAX_MB,
                        ),
                    ),
                    vol.Required(
                        CONF_PLAYLIST_PREFETCH,
                        default=o.get(
                            CONF_PLAYLIST_PREFETCH, DEFAULT_PLAYLIST_PREFETCH
                        ),
                    ): vol.All(
                        vol.Coerce(int), vol.Range(min=0, max=MAX_PLAYLIST_PREFETCH)
                    ),
                    # Per-frame image-processing defaults (overridable per upload).
                    vol.Required(
                        ATTR_MODE, default=o.get(ATTR_MODE, MODE_AUTO)
                    ): vol.In(DITHER_MODES),
                    vol.Required(
                        ATTR_FIT, default=o.get(ATTR_FIT, FIT_COVER)
                    ): vol.In(FIT_MODES),
                    vol.Required(
                        ATTR_SATURATION,
                        default=o.get(ATTR_SATURATION, DEFAULT_SATURATION),
                    ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=3.0)),
                    vol.Required(
                        ATTR_CONTRAST, default=o.get(ATTR_CONTRAST, DEFAULT_CONTRAST)
                    ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=3.0)),
                    vol.Required(
                        ATTR_SHARPEN, default=o.get(ATTR_SHARPEN, DEFAULT_SHARPEN)
                    ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=100.0)),
                    vol.Required(
                        ATTR_TONE, default=o.get(ATTR_TONE, DEFAULT_TONE)
                    ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=100.0)),
                    # Online artwork: default source for the "New artwork"
                    # button, plus optional API keys for keyed providers
                    # (leave a key empty to disable that provider).
                    vol.Required(
                        CONF_DEFAULT_PROVIDER,
                        default=(
                            o.get(CONF_DEFAULT_PROVIDER)
                            if o.get(CONF_DEFAULT_PROVIDER) in PROVIDER_KEYS
                            else PROVIDER_SHUFFLE  # unset or a retired source
                        ),
                    ): vol.In((PROVIDER_SHUFFLE, *PROVIDER_KEYS)),
                    vol.Optional(
                        CONF_NASA_API_KEY,
                        description={"suggested_value": o.get(CONF_NASA_API_KEY)},
                    ): str,
                    vol.Optional(
                        CONF_SMITHSONIAN_KEY,
                        description={"suggested_value": o.get(CONF_SMITHSONIAN_KEY)},
                    ): str,
                    vol.Optional(
                        CONF_UNSPLASH_KEY,
                        description={"suggested_value": o.get(CONF_UNSPLASH_KEY)},
                    ): str,
                    vol.Optional(
                        CONF_PEXELS_KEY,
                        description={"suggested_value": o.get(CONF_PEXELS_KEY)},
                    ): str,
                }
            ),
            errors=errors,
        )


    async def async_step_backend(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Companion connection; the voice button is set up in the panel."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                user_input[CONF_BACKEND_URL] = validate_backend_url(user_input[CONF_BACKEND_URL])
                if len(user_input[CONF_BACKEND_TOKEN]) < 32:
                    raise ValueError("Short bridge token")
            except ValueError:
                errors["base"] = "invalid_backend"
            else:
                try:
                    await async_bridge_request(
                        self.hass, user_input[CONF_BACKEND_URL],
                        user_input[CONF_BACKEND_TOKEN], "GET", "/bridge/state",
                    )
                except BackendUnauthorized:
                    errors["base"] = "backend_auth"
                except BackendUnavailable:
                    errors["base"] = "backend_unreachable"
                else:
                    self._pending.update(user_input)
                    return self.async_create_entry(title="", data=self._pending)
        options = {**self.config_entry.options, **(user_input or {})}
        if self._backend_token is None and not options.get(CONF_BACKEND_TOKEN):
            self._backend_token = secrets.token_urlsafe(32)
        token = options.get(CONF_BACKEND_TOKEN) or self._backend_token
        return self.async_show_form(
            step_id="backend", errors=errors,
            data_schema=vol.Schema({
                vol.Required(CONF_BACKEND_URL, default=options.get(CONF_BACKEND_URL, "")): str,
                vol.Required(CONF_BACKEND_TOKEN, default=token):
                    TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }),
            description_placeholders={
                # Only a token generated here is shown; a saved one stays hidden.
                "companion": self._companion_block(
                    token if token == self._backend_token else "<the bridge token below>"
                ),
            },
        )

    def _companion_block(self, token: str) -> str:
        """This frame's entry for the companion's ``devices`` list."""
        entry = self.config_entry
        try:
            ha_url = get_url(self.hass, allow_external=False, allow_cloud=False)
        except NoURLAvailableError:
            ha_url = "http://homeassistant.local:8123"
        size = {entry.data.get(CONF_WIDTH), entry.data.get(CONF_HEIGHT)}
        device = {
            "id": slugify(frame_display_name(self.hass, entry))[:64] or "frame",
            # Both stay masked on every API surface; see docs/local-backend.md.
            "device_key": "REPLACE_WITH_FULL_DEVICE_KEY",
            "user_id": "REPLACE_WITH_PAIRED_USER_ID",
            "bridge_token": token,
            "ha_url": ha_url,
            "display_type": "315" if size == {1440, 2560} else "133",
        }
        return f"```json\n{json.dumps(device, indent=2)}\n```"

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fraimic account for cloud delivery; verifies the login."""
        errors: dict[str, str] = {}
        o = self.config_entry.options
        if user_input is not None:
            # A blank password keeps the saved one so other options can be
            # changed without re-entering the account.
            password = user_input.get(CONF_CLOUD_PASSWORD) or ""
            if not password and user_input[CONF_CLOUD_EMAIL].strip() == o.get(
                CONF_CLOUD_EMAIL
            ):
                password = o.get(CONF_CLOUD_PASSWORD, "")
            user_input = {**user_input, CONF_CLOUD_PASSWORD: password}
            client = FraimicCloudClient(
                async_get_clientsession(self.hass),
                user_input[CONF_CLOUD_EMAIL].strip(),
                password,
            )
            try:
                await client.async_login()
                self._devices = await client.async_devices()
            except FraimicCloudAuthError:
                errors["base"] = "invalid_auth"
            except FraimicCloudError:
                errors["base"] = "cannot_connect"
            else:
                self._devices = [d for d in self._devices if d.get("device_id")]
                if not self._devices:
                    errors["base"] = "no_devices"
            if not errors:
                self._pending[CONF_CLOUD_EMAIL] = user_input[CONF_CLOUD_EMAIL].strip()
                self._pending[CONF_CLOUD_PASSWORD] = user_input[CONF_CLOUD_PASSWORD]
                return await self.async_step_cloud_device()
        # Suggest an account already used by another frame.
        email = o.get(CONF_CLOUD_EMAIL)
        if not email:
            for other in self.hass.config_entries.async_entries(DOMAIN):
                if other.options.get(CONF_CLOUD_EMAIL):
                    email = other.options[CONF_CLOUD_EMAIL]
                    break
        return self.async_show_form(
            step_id="cloud",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CLOUD_EMAIL, description={"suggested_value": email}
                    ): str,
                    vol.Optional(CONF_CLOUD_PASSWORD, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_cloud_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick which account device this frame is."""
        errors: dict[str, str] = {}
        if user_input is not None:
            from .cloud_delivery import async_release_for_account_change

            try:
                released = await async_release_for_account_change(
                    self.hass, self.config_entry, self._pending[CONF_CLOUD_EMAIL]
                )
            except (FraimicCloudError, OSError):
                released = False
            if released:
                self._pending[CONF_CLOUD_DEVICE_ID] = user_input[CONF_CLOUD_DEVICE_ID]
                return self.async_create_entry(title="", data=self._pending)
            errors["base"] = "cannot_connect"
        host = self.config_entry.data.get(CONF_HOST, "")
        current = self.config_entry.options.get(CONF_CLOUD_DEVICE_ID)
        choices: dict[str, str] = {}
        default = None
        for device in self._devices:
            device_id = str(device.get("device_id") or "")
            if not device_id:
                continue
            label = f"{device.get('device_name') or 'Canvas'} ({device.get('ip_address') or '?'})"
            choices[device_id] = label
            if device_id == current or (
                default is None and device.get("ip_address") == host
            ):
                default = device_id
        if default is None and choices:
            default = next(iter(choices))
        return self.async_show_form(
            step_id="cloud_device",
            errors=errors,
            data_schema=vol.Schema(
                {vol.Required(CONF_CLOUD_DEVICE_ID, default=default): vol.In(choices)}
            ),
        )


def _detect_resolution(info: dict[str, Any]) -> tuple[int, int] | None:
    """Work out the frame's pixel resolution from ``/api/info``, if possible.

    Tries, in order: explicit display dimensions, then model/firmware hints
    matched against the two known Fraimic models (Standard 13.3" -> 1600x1200,
    Large 31.5" -> 1440x2560). Returns ``None`` if it can't tell, so the config
    flow asks the user.
    """
    display = info.get("display") or {}
    width, height = display.get("width"), display.get("height")
    if width and height:
        try:
            resolution = canonical_frame_resolution(int(width), int(height))
        except (TypeError, ValueError):
            pass
        else:
            if (
                resolution[0] < 1
                or resolution[1] < 1
                or resolution[1] % 4
                or frame_bin_size(*resolution) > MAX_BIN_SIZE
            ):
                return None
            return resolution

    hints = " ".join(
        str(info.get(key) or "")
        for key in ("model", "firmware_version")
    ).lower()
    if any(tag in hints for tag in ("2560", "1440", "31.5", "31_5", '31"', "large")):
        return FRAME_MODELS["large"]
    if any(
        tag in hints for tag in ("1600", "1200", "13.3", "13_3", '13"', "standard")
    ):
        return FRAME_MODELS["standard"]
    return None


def _title(host: str) -> str:
    """Human-friendly entry title."""
    if host.lower() in (DEFAULT_HOST, "fraimic"):
        return "Fraimic E-Ink Canvas"
    return f"Fraimic E-Ink Canvas ({host})"
