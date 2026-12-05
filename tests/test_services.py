"""Tests for service orchestration without importing Home Assistant."""

from __future__ import annotations

import asyncio
import hashlib
import sys
import types
from types import SimpleNamespace
from unittest.mock import ANY

import pytest
from conftest import load


def _install_ha_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    aiohttp = types.ModuleType("aiohttp")
    homeassistant = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    core = types.ModuleType("homeassistant.core")
    exceptions = types.ModuleType("homeassistant.exceptions")
    helpers = types.ModuleType("homeassistant.helpers")
    config_validation = types.ModuleType("homeassistant.helpers.config_validation")

    class ConfigEntryState:
        LOADED = object()

    class HomeAssistant:
        pass

    class ServiceCall:
        pass

    class SupportsResponse:
        OPTIONAL = object()
        ONLY = object()

    class HomeAssistantError(Exception):
        pass

    class ServiceValidationError(HomeAssistantError):
        pass

    config_entries.ConfigEntryState = ConfigEntryState
    core.HomeAssistant = HomeAssistant
    core.ServiceCall = ServiceCall
    core.ServiceResponse = dict
    core.SupportsResponse = SupportsResponse
    exceptions.HomeAssistantError = HomeAssistantError
    exceptions.ServiceValidationError = ServiceValidationError
    config_validation.string = str
    config_validation.url = str
    config_validation.entity_id = str
    config_validation.boolean = bool
    config_validation.datetime = lambda value: value
    config_validation.positive_time_period = lambda value: value
    helpers.config_validation = config_validation
    homeassistant.config_entries = config_entries
    homeassistant.core = core
    homeassistant.exceptions = exceptions
    homeassistant.helpers = helpers
    aiohttp.ClientError = OSError
    aiohttp.ClientTimeout = object

    monkeypatch.setitem(sys.modules, "aiohttp", aiohttp)
    monkeypatch.setitem(sys.modules, "homeassistant", homeassistant)
    monkeypatch.setitem(sys.modules, "homeassistant.config_entries", config_entries)
    monkeypatch.setitem(sys.modules, "homeassistant.core", core)
    monkeypatch.setitem(sys.modules, "homeassistant.exceptions", exceptions)
    monkeypatch.setitem(sys.modules, "homeassistant.helpers", helpers)
    monkeypatch.setitem(
        sys.modules, "homeassistant.helpers.config_validation", config_validation
    )


async def _no_render() -> None:
    """Stand-in for ``FraimicClient.wait_for_render`` with no render running."""


def _load_services(monkeypatch: pytest.MonkeyPatch):
    _install_ha_stubs(monkeypatch)
    coordinator = types.ModuleType("fraimic.coordinator")
    coordinator.FraimicConfigEntry = object
    library = types.ModuleType("fraimic.library")
    library.get_library = lambda _hass: None
    render_display = types.ModuleType("fraimic.render.display")
    render_display.async_show_screen = None
    render_schema = types.ModuleType("fraimic.render.schema")
    render_schema.SCREEN_SCHEMA = lambda data: data
    render_schema.ScreenConfig = object
    render_schema.screen_from_dict = lambda data: data
    source = types.ModuleType("fraimic.source")
    source.async_get_source_bytes = None
    screens = types.ModuleType("fraimic.screens")
    screens.AmbiguousScreenNameError = ValueError
    screens.screen_by_key = lambda _entry, _key: None
    scenes = types.ModuleType("fraimic.scenes")
    scenes.get_scene_manager = lambda _hass: None
    scheduled_events = types.ModuleType("fraimic.scheduled_events")
    scheduled_events.RECURRENCE_NONE = "none"
    scheduled_events.RECURRENCES = ("none", "daily", "weekly", "monthly")
    scheduled_events.get_scheduled_events = lambda _hass: None
    monkeypatch.setitem(sys.modules, "fraimic.coordinator", coordinator)
    monkeypatch.setitem(sys.modules, "fraimic.library", library)
    monkeypatch.setitem(sys.modules, "fraimic.render.display", render_display)
    monkeypatch.setitem(sys.modules, "fraimic.render.schema", render_schema)
    monkeypatch.setitem(sys.modules, "fraimic.source", source)
    monkeypatch.setitem(sys.modules, "fraimic.screens", screens)
    monkeypatch.setitem(sys.modules, "fraimic.scenes", scenes)
    monkeypatch.setitem(sys.modules, "fraimic.scheduled_events", scheduled_events)
    for name in (
        "fraimic.services",
    ):
        sys.modules.pop(name, None)
    return load("services")


class _Scheduler:
    busy = False

    def __init__(self) -> None:
        self.events: list[tuple[str, bool | None]] = []

    def begin_external_upload(self) -> None:
        self.events.append(("begin", None))

    def finish_external_upload(self, *, uploaded: bool, hold: bool = True) -> None:
        self.events.append(("finish", uploaded))


def _entry(services) -> SimpleNamespace:
    scheduler = _Scheduler()
    entry = SimpleNamespace(
        domain=services.DOMAIN,
        entry_id="entry-1",
        state=services.ConfigEntryState.LOADED,
        options={},
        runtime_data=SimpleNamespace(scheduler=scheduler),
    )
    entry.scheduler = scheduler
    return entry


def _call(hass: object, data: dict) -> SimpleNamespace:
    return SimpleNamespace(hass=hass, data=data)


def test_upload_image_library_branch_sends_and_releases_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)
    entry = _entry(services)
    calls: list[tuple[str, object, dict]] = []

    class Library:
        async def async_send_to_entry(
            self, image_id: str, target_entry: object, overrides: dict
        ) -> bool:
            calls.append((image_id, target_entry, overrides))
            return True

    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda _domain: [entry],
            async_get_entry=lambda _entry_id: entry,
        )
    )
    monkeypatch.setattr(services, "get_library", lambda _hass: Library())

    asyncio.run(
        services._async_handle_upload_image(
            _call(hass, {services.ATTR_LIBRARY_IMAGE: "img-1"})
        )
    )

    assert calls == [("img-1", entry, {services.ATTR_LIBRARY_IMAGE: "img-1"})]
    assert entry.scheduler.events == [("begin", None), ("finish", True)]


def test_upload_image_library_branch_releases_hold_when_library_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)
    entry = _entry(services)
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda _domain: [entry],
            async_get_entry=lambda _entry_id: entry,
        )
    )
    monkeypatch.setattr(services, "get_library", lambda _hass: None)

    with pytest.raises(services.ServiceValidationError):
        asyncio.run(
            services._async_handle_upload_image(
                _call(hass, {services.ATTR_LIBRARY_IMAGE: "img-1"})
            )
        )

    assert entry.scheduler.events == [("begin", None), ("finish", False)]


def test_upload_image_preview_only_never_touches_the_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)
    entry = _entry(services)
    previews: list[tuple[bytes, str]] = []
    entry.runtime_data.screen_preview_image = SimpleNamespace(
        set_preview=lambda png, mode: previews.append((png, mode))
    )
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda _domain: [entry],
            async_get_entry=lambda _entry_id: entry,
        )
    )

    async def source_bytes(_hass, **kwargs):
        return b"raw:" + kwargs["url"].encode()

    async def convert(_hass, _entry, raw, overrides):
        assert raw == b"raw:https://example.com/a.png"
        return b"bin", b"png", overrides[services.ATTR_MODE]

    async def fail_upload(*_args, **_kwargs):
        raise AssertionError("preview_only must not upload")

    monkeypatch.setattr(services, "async_get_source_bytes", source_bytes)
    monkeypatch.setattr(services, "async_convert_for_entry", convert)
    monkeypatch.setattr(services, "async_render_and_upload", fail_upload)

    asyncio.run(
        services._async_handle_upload_image(
            _call(hass, {
                services.ATTR_URL: "https://example.com/a.png",
                services.ATTR_MODE: "bayer",
                services.ATTR_PREVIEW_ONLY: True,
            })
        )
    )

    assert previews == [(b"png", "bayer")]
    assert entry.scheduler.events == []


@pytest.mark.parametrize("delivery", ["lan_timeout", "cloud"])
def test_accepted_delivery_updates_only_confirmed_display(
    monkeypatch: pytest.MonkeyPatch,
    delivery,
) -> None:
    services = _load_services(monkeypatch)

    async def convert(*_args: object, **_kwargs: object) -> tuple[bytes, bytes, str]:
        return b"packed", b"preview", "none"

    class Client:
        wait_for_render = staticmethod(_no_render)

        async def upload_image(self, _data: bytes) -> None:
            raise services.FraimicTimeoutError("redraw response timed out")

    class Power:
        def superseded(self, *_args: object) -> bool:
            return False

        def __init__(self) -> None:
            self.recorded: list[tuple[str, str]] = []

        def begin(self, _trigger: str) -> object:
            return object()

        def skip_reason(self, *_args: object) -> None:
            return None

        async def async_record_upload(self, content_hash: str, trigger: str) -> None:
            self.recorded.append((content_hash, trigger))

        def schedule_sleep(self) -> None:
            return None

        def finish(self, _token: object) -> None:
            return None

    power = Power()
    cloud_deliveries = []

    class Cloud:
        async def async_deliver(self, data, *, title, preview_png, source=None):
            cloud_deliveries.append((data, title))

    runtime = SimpleNamespace(
        scheduler=None,
        power=power,
        upload_lock=asyncio.Lock(), send_seq=0,
        client=Client(),
        coordinator=SimpleNamespace(data={}),
        send_queue=None,
        last_preview=None,
        displayed_preview=None,
        preview_image=None,
        cloud=Cloud() if delivery == "cloud" else None,
    )

    def set_displayed_preview(preview: bytes, _mode: str) -> None:
        runtime.last_preview = preview
        runtime.displayed_preview = preview

    runtime.set_displayed_preview = set_displayed_preview
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)
    monkeypatch.setattr(services, "async_convert_for_entry", convert)

    result = asyncio.run(
        services.async_render_and_upload(
            SimpleNamespace(), entry, b"source", hold_playlist=False
        )
    )

    if delivery == "cloud":
        assert cloud_deliveries == [(b"packed", "image")]
        assert result["uploaded"] is False
        assert result["displayed"] is False
        assert result["queued"] is True
        assert result["cloud_queued"] is True
        assert runtime.displayed_preview is None
        assert power.recorded == []
    else:
        assert result["uploaded"] is True
        assert result["displayed"] is True
        assert runtime.last_preview == b"preview"
        assert runtime.displayed_preview == b"preview"
        assert power.recorded == [(result["content_hash"], services.TRIGGER_MANUAL)]


def test_deferred_render_does_not_replace_displayed_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)

    async def convert(*_args: object, **_kwargs: object) -> tuple[bytes, bytes, str]:
        return b"packed", b"deferred-preview", "none"

    class Power:
        def superseded(self, *_args: object) -> bool:
            return False

        def begin(self, _trigger: str) -> object:
            return object()

        def skip_reason(self, *_args: object) -> str:
            return "low_battery"

        def finish(self, _token: object) -> None:
            return None

    entry = SimpleNamespace(
        data={},
        options={},
        runtime_data=SimpleNamespace(
            scheduler=None,
            power=Power(),
            upload_lock=asyncio.Lock(), send_seq=0,
            client=SimpleNamespace(wait_for_render=_no_render),
            coordinator=SimpleNamespace(data={}),
            send_queue=None,
            last_preview=b"current-preview",
            displayed_preview=b"current-preview",
            preview_image=None,
        )
    )
    monkeypatch.setattr(services, "async_convert_for_entry", convert)

    result = asyncio.run(
        services.async_render_and_upload(
            SimpleNamespace(),
            entry,
            b"source",
            hold_playlist=False,
            trigger="playlist",
        )
    )

    assert result["displayed"] is False
    assert entry.runtime_data.last_preview == b"deferred-preview"
    assert entry.runtime_data.displayed_preview == b"current-preview"


def test_duplicate_render_refreshes_versioned_displayed_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)

    async def convert(*_args: object, **_kwargs: object) -> tuple[bytes, bytes, str]:
        return b"packed", b"fresh-preview", "none"

    class Power:
        def superseded(self, *_args: object) -> bool:
            return False

        def begin(self, _trigger: str) -> object:
            return object()

        def skip_reason(self, *_args: object) -> str:
            return services.SKIP_DUPLICATE

        def finish(self, _token: object) -> None:
            return None

    refreshed: list[tuple[bytes, str]] = []
    runtime = SimpleNamespace(
        scheduler=None,
        power=Power(),
        upload_lock=asyncio.Lock(), send_seq=0,
        client=SimpleNamespace(wait_for_render=_no_render),
        coordinator=SimpleNamespace(data={}),
        send_queue=None,
        last_preview=b"old-preview",
        displayed_preview=b"old-preview",
        preview_image=None,
    )

    def set_displayed_preview(preview: bytes, mode: str) -> None:
        refreshed.append((preview, mode))
        runtime.last_preview = preview
        runtime.displayed_preview = preview

    runtime.set_displayed_preview = set_displayed_preview
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)
    monkeypatch.setattr(services, "async_convert_for_entry", convert)

    result = asyncio.run(
        services.async_render_and_upload(
            SimpleNamespace(), entry, b"source", hold_playlist=False
        )
    )

    assert result["displayed"] is True
    assert result["uploaded"] is False
    assert refreshed == [(b"fresh-preview", "none")]


def test_convert_rejects_invalid_height_before_rendering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)
    entry = SimpleNamespace(
        data={services.CONF_WIDTH: 1600, services.CONF_HEIGHT: 1201},
        options={},
    )

    with pytest.raises(services.HomeAssistantError, match="not divisible by 4"):
        asyncio.run(
            services.async_convert_for_entry(SimpleNamespace(), entry, b"source")
        )


@pytest.mark.parametrize('outcome', ['awake', 'asleep', 'probe_timeout', 'upload_timeout', 'upload_error', 'cleanup_error', 'deferred', 'cloud_pending'])
@pytest.mark.parametrize("one_shot", [True, False])
def test_hybrid_selects_once_before_upload(monkeypatch, outcome, one_shot):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    entry = SimpleNamespace(data={}, options={'delivery_mode': 'hybrid'})
    events = []

    async def probe():
        events.append('probe')
        if outcome == 'asleep':
            raise services.FraimicConnectionError('asleep')
        if outcome == 'probe_timeout':
            raise TimeoutError('probe timeout')
        return {'percent': 90}

    async def cancel():
        events.append('cancel')
        if outcome == 'cleanup_error':
            raise services.FraimicCloudError('cloud unavailable')

    async def upload(_data):
        events.append('local')
        assert runtime.sending_preview == (b'preview', 'Artwork')
        if outcome == 'upload_timeout':
            raise services.FraimicTimeoutError('redraw timeout')
        if outcome == 'upload_error':
            raise services.FraimicConnectionError('connection lost during upload')

    async def deliver(_data, *, title, preview_png, source=None):
        events.append('cloud')
        assert runtime.sending_preview == (b'preview', 'Artwork')

    power = SimpleNamespace(
        superseded=Mock(return_value=False),
        begin=Mock(return_value=1), finish=Mock(),
        skip_reason=Mock(return_value='low_battery' if outcome == 'deferred' else None),
        async_record_upload=AsyncMock(), async_invalidate_display=AsyncMock(),
        schedule_sleep=Mock(),
    )
    runtime = SimpleNamespace(
        power=power, cloud=SimpleNamespace(has_image=outcome == 'cloud_pending', async_deliver=deliver, async_cancel_delivery=cancel),
        client=SimpleNamespace(
            get_battery=probe, upload_image=upload, wait_for_render=_no_render
        ),
        scheduler=None, coordinator=SimpleNamespace(
            data={'battery': {'percent': 1, 'cycles': 50}, 'device': {'name': 'Frame'}},
            async_set_frame_online=Mock(),
        ), upload_lock=asyncio.Lock(), send_seq=0,
        send_queue=Mock(), set_displayed_preview=Mock(), last_preview=None, preview_image=None,
    )
    entry.runtime_data = runtime
    call = services.async_render_and_upload(
        None, entry, b'', rendered=(b'packed', b'preview', 'none'),
        queue_if_asleep=one_shot, hold_playlist=False,
        # A previous locally displayed scheduler hash must not bypass Hybrid's
        # shared power accounting after a cloud image could have replaced it.
        skip_if_hash=hashlib.sha256(b'packed').hexdigest(),
    )
    if outcome in ('upload_error', 'cleanup_error'):
        with pytest.raises(services.HomeAssistantError):
            asyncio.run(call)
        assert events == ['probe', 'cancel'] + (['local'] if outcome == 'upload_error' else [])
        runtime.set_displayed_preview.assert_not_called()
    else:
        result = asyncio.run(call)
        cloud = outcome in ('asleep', 'probe_timeout', 'cloud_pending') or (outcome == 'deferred' and one_shot)
        deferred = outcome == 'deferred' and not one_shot
        assert events == (['cloud'] if outcome == 'cloud_pending' else ['probe', 'cloud'] if cloud else ['probe'] if deferred else ['probe', 'cancel', 'local'])
        assert result['uploaded'] is (not cloud and not deferred)
        assert result['queued'] is cloud
        assert runtime.set_displayed_preview.call_count == int(not cloud and not deferred)
        assert power.async_invalidate_display.await_count == int(cloud)
        assert power.async_record_upload.await_count == int(not cloud and not deferred)
        if outcome in ('asleep', 'probe_timeout', 'cloud_pending'):
            power.skip_reason.assert_not_called()
    online = outcome not in ('asleep', 'probe_timeout')
    if outcome == 'cloud_pending':
        runtime.coordinator.async_set_frame_online.assert_not_called()
    else:
        runtime.coordinator.async_set_frame_online.assert_called_once_with(online)
    if online and outcome != 'cloud_pending':
        snapshot = power.skip_reason.call_args.args[3]
        assert snapshot == {'battery': {'percent': 90, 'cycles': 50}, 'device': {'name': 'Frame'}}
    assert runtime.sending_preview is None
    power.finish.assert_called_once_with(1)
    runtime.send_queue.async_upload_or_queue.assert_not_called()


@pytest.mark.parametrize(
    "state",
    [
        "unchanged",
        "pending",
        "too_late",
        "expired_during_render",
        "briefing_stale_at_wake",
        "briefing_stale_during_wake",
    ],
)
def test_temporary_overlay_cloud_refresh_does_not_postpone_wake_or_send_stale_content(monkeypatch, state):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    packed = b"same pixels" if state == "unchanged" else b"new pixels"
    briefing_deadlines = {
        "briefing_stale_at_wake": 1_120,
        "briefing_stale_during_wake": 1_400,
    }
    controller = SimpleNamespace(
        base=(b"clean art", b"clean preview", "none"), art=None, source=None, inherit=True, title="Art",
        submitted_hash=hashlib.sha256(b"same pixels").hexdigest(), submitted_via_cloud=True,
        composed_valid_until=briefing_deadlines.get(state),
        active=True, expires_at=1_200 if state == "too_late" else 4_000,
        signature=lambda *_: "expired" if state == "expired_during_render" else "active",
        async_compose=AsyncMock(return_value=((packed, b"png", "none"), "active", 1)),
        async_accept=AsyncMock(),
    )
    cloud = SimpleNamespace(
        has_image=state == "pending", delivery_deadline=1_500, wake_interval=300,
        async_deliver=AsyncMock(),
    )
    power = SimpleNamespace(
        begin=Mock(return_value=1), finish=Mock(), superseded=Mock(return_value=False)
    )
    runtime = SimpleNamespace(
        temporary_overlays=controller, scheduler=None, cloud=cloud, power=power,
        upload_lock=asyncio.Lock(), send_seq=0, sending_preview=None,
    )
    monkeypatch.setattr(services.time, "time", lambda: 1_000)
    choose_transport = AsyncMock(return_value=True)
    monkeypatch.setattr(services, "async_use_cloud", choose_transport)
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)
    result = asyncio.run(services.async_render_and_upload(
        SimpleNamespace(), entry, b"", hold_playlist=False, overlay_refresh=True,
    ))
    assert result["uploaded"] is False
    assert not result.get("displayed")
    cloud.async_deliver.assert_not_awaited()
    if state == "unchanged":
        assert result["unchanged"]
        controller.async_accept.assert_awaited_once()
        choose_transport.assert_not_awaited()
    else:
        assert result["deferred"]
        assert result["mode"] == "none"
        assert result["content_hash"] == hashlib.sha256(packed).hexdigest()
        controller.async_accept.assert_not_awaited()


@pytest.mark.parametrize("overlay_refresh", [True, False])
@pytest.mark.parametrize(("backend_pull", "next_wake"), [(False, None), (True, 1_050), (True, 1_400), (True, None), (True, 900)])
def test_temporary_briefing_reserves_delivery_time(monkeypatch, overlay_refresh, backend_pull, next_wake):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    controller = SimpleNamespace(
        base=(b"clean art", b"clean preview", "none"),
        art=None,
        inherit=True,
        source=None,
        title="Art",
        submitted_via_cloud=False,
        candidate_valid_until=1_250 if backend_pull else 1_029,
        signature=lambda *_: "active",
        async_compose=AsyncMock(
            return_value=((b"new pixels", b"png", "none"), "active", 1)
        ),
        async_accept=AsyncMock(),
    )
    power = SimpleNamespace(
        superseded=Mock(return_value=False),
        begin=Mock(return_value=1), finish=Mock(), skip_reason=Mock(return_value=None),
        async_record_upload=AsyncMock(), schedule_sleep=Mock(),
    )
    client = SimpleNamespace(upload_image=AsyncMock(), wait_for_render=_no_render)
    runtime = SimpleNamespace(
        temporary_overlays=controller,
        backend=SimpleNamespace(next_wake=next_wake, async_deliver=AsyncMock()) if backend_pull else None,
        scheduler=SimpleNamespace(
            enabled=True, queue=SimpleNamespace(interval=600), finish_external_upload=Mock(),
        ),
        cloud=None,
        power=power,
        client=client,
        upload_lock=asyncio.Lock(), send_seq=0,
        sending_preview=None,
        coordinator=SimpleNamespace(data={}),
        set_displayed_preview=Mock(),
    )
    monkeypatch.setattr(services.time, "time", lambda: 1_000)
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)

    result = asyncio.run(
        services.async_render_and_upload(
            SimpleNamespace(), entry, b"", hold_playlist=False, overlay_refresh=overlay_refresh,
            rendered=controller.base,
        )
    )

    runtime.scheduler.finish_external_upload.assert_not_called()
    if backend_pull and next_wake == 1_050:
        assert result["backend_queued"] is True
        assert result["displayed"] is False
        runtime.backend.async_deliver.assert_awaited_once_with(b"new pixels", expires_at=1_250, title=ANY, preview_png=ANY, source=ANY)
        assert controller.async_accept.await_args.args[4] == controller.signature()
        client.upload_image.assert_not_awaited()
    elif overlay_refresh:
        assert result["skip_reason"] == "briefing_expires_before_delivery"
        assert result["deferred"] is True
        client.upload_image.assert_not_awaited()
        controller.async_accept.assert_not_awaited()
    else:
        if backend_pull:
            assert result["backend_queued"] is True
            runtime.backend.async_deliver.assert_awaited_once_with(b"clean art", expires_at=None, title=ANY, preview_png=ANY, source=ANY)
            client.upload_image.assert_not_awaited()
        else:
            assert result["uploaded"] is True
            client.upload_image.assert_awaited_once_with(b"clean art")
        assert controller.candidate_valid_until is None
        assert controller.async_accept.await_args.args[0] == controller.base
        assert controller.async_accept.await_args.args[4] != controller.signature()


@pytest.mark.parametrize("user_initiated", [True, False])
def test_busy_backend_rejects_user_send_and_defers_automatic_send(monkeypatch, user_initiated):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    busy = load("backend_errors").BackendBusy
    runtime = SimpleNamespace(
        backend=SimpleNamespace(async_deliver=AsyncMock(side_effect=busy("busy"))),
        power=SimpleNamespace(begin=Mock(return_value=1), finish=Mock(),
                              skip_reason=Mock(return_value=None)),
        coordinator=SimpleNamespace(data={}), upload_lock=asyncio.Lock(), send_seq=0,
    )
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)

    async def run():
        return await services.async_render_and_upload(
            SimpleNamespace(), entry, b"", hold_playlist=False,
            rendered=(b"pixels", None, "none"), queue_if_asleep=user_initiated,
        )

    if user_initiated:
        with pytest.raises(services.ServiceValidationError, match="backend is busy"):
            asyncio.run(run())
    else:
        result = asyncio.run(run())
        assert result["skip_reason"] == "backend_busy"
        assert not result["queued"]
    runtime.power.finish.assert_called_once_with(1)


@pytest.mark.parametrize("battery", [5, 80])
@pytest.mark.parametrize("superseded", [False, True])
@pytest.mark.parametrize("matching_lan_hash", [False, True])
def test_backend_preserves_coalescing_and_low_battery_gates(
    monkeypatch, battery, superseded, matching_lan_hash
):
    import hashlib
    from unittest.mock import AsyncMock

    services = _load_services(monkeypatch)
    power = load("power")
    entry = SimpleNamespace(data={}, options={})
    manager = power.FraimicPowerManager(SimpleNamespace(), entry)
    if matching_lan_hash:
        manager.last_hash = hashlib.sha256(b"pixels").hexdigest()
    runtime = SimpleNamespace(
        backend=SimpleNamespace(async_deliver=AsyncMock()), power=manager,
        coordinator=SimpleNamespace(data={"battery": {"percent": battery}}),
        upload_lock=asyncio.Lock(), send_seq=0,
    )
    entry.runtime_data = runtime

    async def render(*_args, **_kwargs):
        if superseded:
            manager.begin(power.TRIGGER_SCHEDULED)
        return b"pixels", None, "none"

    monkeypatch.setattr(services, "async_convert_for_entry", render)
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))
    result = asyncio.run(services.async_render_and_upload(
        SimpleNamespace(), entry, b"", hold_playlist=False, trigger=power.TRIGGER_PLAYLIST,
    ))
    reason = power.SKIP_COALESCED if superseded else power.SKIP_LOW_BATTERY if battery < 25 else None
    assert result["skip_reason"] == reason
    assert result["backend_queued"] is (reason is None)
    if reason is None:
        runtime.backend.async_deliver.assert_awaited_once_with(b"pixels", expires_at=None, title=ANY, preview_png=ANY, source=ANY)
    else:
        runtime.backend.async_deliver.assert_not_awaited()


def test_backend_manual_send_supersedes_automatic_render(monkeypatch):
    from unittest.mock import AsyncMock

    services = _load_services(monkeypatch)
    power = load("power")
    entry = SimpleNamespace(data={}, options={})
    runtime = SimpleNamespace(
        backend=SimpleNamespace(async_deliver=AsyncMock()),
        power=power.FraimicPowerManager(SimpleNamespace(), entry),
        coordinator=SimpleNamespace(data={}), upload_lock=asyncio.Lock(), send_seq=0,
    )
    entry.runtime_data = runtime
    rendering = asyncio.Event()
    manual_started = asyncio.Event()

    async def render(_hass, _entry, raw, *_args, **_kwargs):
        if raw == b"automatic":
            rendering.set()
            await manual_started.wait()
        return raw, None, "none"

    monkeypatch.setattr(services, "async_convert_for_entry", render)
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))

    async def send_manual():
        manual_started.set()
        return await services.async_render_and_upload(
            SimpleNamespace(), entry, b"manual", hold_playlist=False,
            trigger=power.TRIGGER_MANUAL, queue_if_asleep=True,
        )

    async def run():
        automatic = asyncio.create_task(services.async_render_and_upload(
            SimpleNamespace(), entry, b"automatic", hold_playlist=False,
            trigger=power.TRIGGER_PLAYLIST,
        ))
        await rendering.wait()
        manual = asyncio.create_task(send_manual())
        return await asyncio.gather(automatic, manual)

    automatic, manual = asyncio.run(run())
    assert automatic["skip_reason"] == power.SKIP_COALESCED
    assert automatic["deferred"] is True
    assert manual["backend_queued"] is True
    runtime.backend.async_deliver.assert_awaited_once_with(b"manual", expires_at=None, title=ANY, preview_png=ANY, source=ANY)


def test_active_overlay_reads_updated_data_and_uploads_only_changed_pixels(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    progress = {"completed": 1}
    power = SimpleNamespace(
        superseded=Mock(return_value=False),
        last_hash=None, begin=Mock(return_value=1), finish=Mock(), schedule_sleep=Mock(),
    )
    power.skip_reason = lambda content_hash, *_: services.SKIP_DUPLICATE if power.last_hash == content_hash else None

    async def record(content_hash, _trigger):
        power.last_hash = content_hash

    power.async_record_upload = record

    async def compose(*_args):
        return (f"routine {progress['completed']}/6".encode(), b"png", "none"), "config", 1

    controller = SimpleNamespace(
        base=(b"same art", b"preview", "none"), art=None, source=None, inherit=True, title="Art",
        async_compose=compose, async_accept=AsyncMock(), signature=lambda *_: "config",
    )
    client = SimpleNamespace(upload_image=AsyncMock(), wait_for_render=_no_render)
    runtime = SimpleNamespace(
        temporary_overlays=controller, scheduler=None, cloud=None, power=power,
        client=client, upload_lock=asyncio.Lock(), send_seq=0, coordinator=SimpleNamespace(data={}),
        send_queue=None, set_displayed_preview=Mock(),
    )
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)

    async def run():
        for value in (1, 1, 2):
            progress["completed"] = value
            await services.async_render_and_upload(
                SimpleNamespace(), entry, b"", hold_playlist=False, overlay_refresh=True,
            )

    asyncio.run(run())
    assert [call.args[0] for call in client.upload_image.await_args_list] == [b"routine 1/6", b"routine 2/6"]
    assert controller.base[0] == b"same art"


@pytest.mark.parametrize("change_during", ["composition", "transport_probe"])
def test_regular_send_recomposes_when_overlay_changes(monkeypatch, change_during):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    signature = {"value": "active"}
    clean = (b"clean", b"clean-preview", "none")

    async def compose(source, *_args):
        assert source == clean
        if signature["value"] == "expired":
            return clean, "expired", 0
        if change_during == "composition":
            signature["value"] = "expired"
        return (b"composite", b"preview", "none"), "active", 1

    controller = SimpleNamespace(
        composed_valid_until=None,
        async_compose=AsyncMock(side_effect=compose),
        async_accept=AsyncMock(),
        signature=lambda *_: signature["value"],
    )
    power = SimpleNamespace(
        superseded=Mock(return_value=False),
        begin=Mock(return_value=1), finish=Mock(), skip_reason=Mock(return_value=None),
        async_record_upload=AsyncMock(), schedule_sleep=Mock(),
    )
    client = SimpleNamespace(upload_image=AsyncMock(), wait_for_render=_no_render)
    runtime = SimpleNamespace(
        temporary_overlays=controller,
        scheduler=None,
        cloud=None,
        power=power,
        client=client,
        upload_lock=asyncio.Lock(), send_seq=0,
        coordinator=SimpleNamespace(data={}),
        sending_preview=None,
        set_displayed_preview=Mock(),
    )

    async def choose_transport(_entry):
        signature["value"] = "expired"
        return False

    monkeypatch.setattr(services, "async_use_cloud", choose_transport)
    monkeypatch.setattr(
        services,
        "async_convert_for_entry",
        AsyncMock(return_value=(b"clean", b"clean-preview", "none")),
    )
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)

    result = asyncio.run(
        services.async_render_and_upload(
            SimpleNamespace(), entry, b"source", hold_playlist=False
        )
    )

    assert result["uploaded"] is True
    assert controller.async_compose.await_count == 2
    client.upload_image.assert_awaited_once_with(b"clean")
    assert controller.async_accept.await_args.args[0] == clean
    assert controller.async_accept.await_args.args[4] == "expired"


@pytest.mark.parametrize(
    "active,accepted,fresh",
    [
        (False, True, False),
        (True, True, False),
        (False, False, False),
        (True, True, True),
    ],
)
def test_only_accepted_expired_overlay_bypasses_low_battery(
    monkeypatch, active, accepted, fresh
):
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    monkeypatch.setattr(services.time, "time", lambda: 1000)
    power_module = load("power")
    controller = SimpleNamespace(
        base=(b"clean", b"png", "none"),
        art=None,
        inherit=True,
        source=None,
        title="Art",
        active=active,
        composed_valid_until=900 if accepted else None,
        candidate_valid_until=2000 if active else None,
        candidate_briefing_valid_until=1500 if fresh else None,
        signature=lambda *_: "[]",
        async_compose=AsyncMock(return_value=((b"clean", b"png", "none"), "[]", 0)),
        async_accept=AsyncMock(),
    )
    client = SimpleNamespace(upload_image=AsyncMock(), wait_for_render=_no_render)
    runtime = SimpleNamespace(
        temporary_overlays=controller,
        scheduler=None,
        cloud=None,
        client=client,
        upload_lock=asyncio.Lock(), send_seq=0,
        coordinator=SimpleNamespace(data={"battery": {"percent": 18}}),
        send_queue=None,
        set_displayed_preview=Mock(),
        preview_image=None,
    )
    entry = SimpleNamespace(entry_id="frame", data={}, options={}, runtime_data=runtime)
    power = power_module.FraimicPowerManager(SimpleNamespace(), entry)
    power._async_save = AsyncMock()
    power.schedule_sleep = Mock()
    runtime.power = power
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))
    result = asyncio.run(
        services.async_render_and_upload(
            SimpleNamespace(),
            entry,
            b"",
            hold_playlist=False,
            overlay_refresh=True,
            trigger=power_module.TRIGGER_OVERLAY,
        )
    )
    restores = accepted and not fresh
    assert result["uploaded"] == restores
    assert client.upload_image.await_count == int(restores)
    assert controller.async_accept.await_count == int(restores)
    if not restores:
        assert result["skip_reason"] == power_module.SKIP_LOW_BATTERY


@pytest.mark.parametrize("newer_manual", [True, False])
def test_sends_behind_a_render_collapse_to_the_newest(monkeypatch, newer_manual):
    """A second upload mid-render would overwrite the bytes still being drawn."""
    from unittest.mock import AsyncMock, Mock

    services = _load_services(monkeypatch)
    rendered = asyncio.Event()

    async def wait_for_render() -> None:
        await rendered.wait()

    client = SimpleNamespace(upload_image=AsyncMock(), wait_for_render=wait_for_render)
    power = SimpleNamespace(
        superseded=Mock(return_value=False),
        begin=Mock(return_value=1), finish=Mock(), skip_reason=Mock(return_value=None),
        async_record_upload=AsyncMock(), schedule_sleep=Mock(),
    )
    runtime = SimpleNamespace(
        scheduler=None, cloud=None, power=power, client=client,
        upload_lock=asyncio.Lock(), send_seq=0, sending_preview=None,
        coordinator=SimpleNamespace(data={}), set_displayed_preview=Mock(),
    )
    monkeypatch.setattr(services, "async_use_cloud", AsyncMock(return_value=False))
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)

    def send(art: bytes, trigger: str = services.TRIGGER_MANUAL):
        return services.async_render_and_upload(
            SimpleNamespace(), entry, b"", hold_playlist=False,
            rendered=(art, b"png", "none"), trigger=trigger,
        )

    async def run():
        first = asyncio.create_task(send(b"first"))
        await asyncio.sleep(0)
        # An automatic send could still be refused by the power policy, so it
        # never replaces a waiting manual one.
        camera = asyncio.create_task(send(b"camera", "camera"))
        await asyncio.sleep(0)
        second = asyncio.create_task(send(b"second")) if newer_manual else None
        await asyncio.sleep(0)
        rendered.set()
        return await first, await camera, (await second) if second else None

    first, camera, second = asyncio.run(run())

    if newer_manual:
        assert first["skip_reason"] == camera["skip_reason"] == services.SKIP_COALESCED
        assert second["uploaded"] is True
        client.upload_image.assert_awaited_once_with(b"second")
    else:
        assert first["uploaded"] is camera["uploaded"] is True
        assert [c.args[0] for c in client.upload_image.await_args_list] == [
            b"first", b"camera",
        ]


def _bin_hass(entry):
    async def run_in_executor(func, *args):
        return func(*args)

    return SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda _domain: [entry],
            async_get_entry=lambda _entry_id: entry,
        ),
        async_add_executor_job=run_in_executor,
    )


_LARGE_BIN_SIZE = 2_304_000


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        (b"\x11" * (_LARGE_BIN_SIZE - 1), "2304000"),
        # One pixel uses the panel's unused nibble 4.
        (b"\x14" + b"\x11" * (_LARGE_BIN_SIZE - 1), "Spectra 6 inks"),
    ],
    ids=["wrong_size", "unused_nibble"],
)
def test_upload_bin_rejects_invalid_buffers_before_touching_the_frame(
    monkeypatch: pytest.MonkeyPatch, payload: bytes, match: str
) -> None:
    services = _load_services(monkeypatch)
    entry = _entry(services)
    entry.data = {services.CONF_WIDTH: 1440, services.CONF_HEIGHT: 2560}
    hass = _bin_hass(entry)

    async def source_bytes(_hass, **_kwargs):
        return payload

    async def fail_upload(*_args, **_kwargs):
        raise AssertionError("an invalid buffer must not upload")

    monkeypatch.setattr(services, "async_get_source_bytes", source_bytes)
    monkeypatch.setattr(services, "async_render_and_upload", fail_upload)

    with pytest.raises(services.ServiceValidationError, match=match):
        asyncio.run(
            services._async_handle_upload_bin(
                _call(hass, {services.ATTR_PATH: "/media/fraimic/a.bin"})
            )
        )

    # The guard is taken first and always released, even on rejection.
    assert entry.scheduler.events == [("begin", None), ("finish", False)]


def test_upload_bin_sends_the_file_unchanged_and_releases_the_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _load_services(monkeypatch)
    entry = _entry(services)
    entry.data = {services.CONF_WIDTH: 1440, services.CONF_HEIGHT: 2560}
    entry.runtime_data.coordinator = SimpleNamespace(async_update_listeners=lambda: None)
    hass = _bin_hass(entry)
    payload = b"\x12\x35\x60" * (_LARGE_BIN_SIZE // 3)
    assert len(payload) == services.frame_bin_size(1440, 2560)
    captured: dict = {}

    async def source_bytes(_hass, **kwargs):
        captured["path"] = kwargs["path"]
        return payload

    def fake_bin_to_png(data, width, height, preview_rotate=0):
        captured["preview_args"] = (data, width, height, preview_rotate)
        return b"png"

    async def upload(_hass, _entry, raw, overrides, **kwargs):
        captured["raw"] = raw
        captured["overrides"] = overrides
        captured["kwargs"] = kwargs
        return {"uploaded": True}

    monkeypatch.setattr(services, "async_get_source_bytes", source_bytes)
    monkeypatch.setattr(services, "bin_to_png", fake_bin_to_png)
    monkeypatch.setattr(services, "async_render_and_upload", upload)

    asyncio.run(
        services._async_handle_upload_bin(
            _call(hass, {services.ATTR_PATH: "/media/fraimic/art.bin"})
        )
    )

    assert captured["path"] == "/media/fraimic/art.bin"
    assert captured["preview_args"] == (payload, 1440, 2560, 0)
    assert captured["overrides"] == {}
    assert captured["kwargs"]["rendered"] == (payload, b"png", "bin")
    assert captured["kwargs"]["title"] == "art.bin"
    assert entry.scheduler.events == [("begin", None), ("finish", True)]
