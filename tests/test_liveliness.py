"""Liveliness checks (tcp / icmp) and how the coordinator uses them."""

import asyncio
import sys
import types
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import load
from test_coordinator_availability import coordinator_module  # noqa: F401


def _liveliness():
    return load("liveliness")


# --------------------------------------------------------------------- tcp


def test_tcp_alive_when_a_port_accepts_and_dead_when_closed():
    module = _liveliness()

    async def scenario():
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            alive = await module.async_tcp_alive("127.0.0.1", port, timeout=2)
        dead = await module.async_tcp_alive("127.0.0.1", port, timeout=2)
        return alive, dead

    alive, dead = asyncio.run(scenario())
    assert alive is True
    assert dead is False


def test_tcp_unresolvable_host_is_not_alive():
    module = _liveliness()
    assert asyncio.run(module.async_tcp_alive("nonexistent.invalid", 80, 2)) is False


# -------------------------------------------------------------------- icmp


def _install_icmplib(monkeypatch, behaviour):
    """Install a fake ``icmplib`` whose ``async_ping`` runs ``behaviour``."""
    fake = types.ModuleType("icmplib")

    class ICMPLibError(Exception):
        pass

    class SocketPermissionError(ICMPLibError):
        pass

    fake.ICMPLibError = ICMPLibError
    fake.SocketPermissionError = SocketPermissionError
    fake.async_ping = behaviour(fake)
    monkeypatch.setitem(sys.modules, "icmplib", fake)
    return fake


def test_icmp_alive_uses_unprivileged_sockets_first(monkeypatch):
    calls = []

    def behaviour(_fake):
        async def async_ping(host, count, timeout, privileged):
            calls.append(privileged)
            return types.SimpleNamespace(is_alive=True)

        return async_ping

    _install_icmplib(monkeypatch, behaviour)
    assert asyncio.run(_liveliness().async_icmp_alive("frame")) is True
    assert calls == [False]


def test_icmp_retries_with_raw_sockets_when_unprivileged_is_refused(monkeypatch):
    calls = []

    def behaviour(fake):
        async def async_ping(host, count, timeout, privileged):
            calls.append(privileged)
            if not privileged:
                raise fake.SocketPermissionError("no")
            return types.SimpleNamespace(is_alive=False)

        return async_ping

    _install_icmplib(monkeypatch, behaviour)
    assert asyncio.run(_liveliness().async_icmp_alive("frame")) is False
    assert calls == [False, True]


def test_icmp_without_any_permission_is_unavailable_not_offline(monkeypatch):
    def behaviour(fake):
        async def async_ping(host, count, timeout, privileged):
            raise fake.SocketPermissionError("no")

        return async_ping

    _install_icmplib(monkeypatch, behaviour)
    module = _liveliness()
    with pytest.raises(module.LivelinessUnavailable, match="elevated privileges"):
        asyncio.run(module.async_icmp_alive("frame"))


def test_icmp_lookup_errors_mean_not_alive(monkeypatch):
    def behaviour(fake):
        async def async_ping(host, count, timeout, privileged):
            raise fake.ICMPLibError("name lookup failed")

        return async_ping

    _install_icmplib(monkeypatch, behaviour)
    assert asyncio.run(_liveliness().async_icmp_alive("frame")) is False


def test_icmp_missing_package_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "icmplib", None)  # import raises ImportError
    module = _liveliness()
    with pytest.raises(module.LivelinessUnavailable, match="icmplib"):
        asyncio.run(module.async_icmp_alive("frame"))


def test_check_rejects_unknown_methods():
    with pytest.raises(ValueError):
        asyncio.run(_liveliness().async_check("http", "frame"))


# --------------------------------------------------------------- coordinator


def _probe_coordinator(module, *, method, alive, online):
    c = object.__new__(module.FraimicDataUpdateCoordinator)
    c.config_entry = types.SimpleNamespace(
        options={module.CONF_LIVELINESS_CHECK: method}, title="Frame", runtime_data=None
    )
    c.client = types.SimpleNamespace(
        host="frame", wrong_device=None, get_battery=AsyncMock(), last_response=None
    )
    c.frame_online = online
    c._liveliness_misses = 0
    c._last_liveliness_check = 0.0
    c._liveliness_unavailable_logged = False
    c.async_set_frame_online = Mock(
        side_effect=lambda value, **_: setattr(c, "frame_online", value)
    )
    c.async_request_refresh = AsyncMock()
    c._async_contact_seen = Mock()
    c._async_cloud_snapshot = AsyncMock(return_value=None)
    c.async_set_updated_data = Mock()
    c._async_save_cache = AsyncMock()
    # frame_busy reads runtime_data.upload_lock; None means not busy.
    module_alive = AsyncMock(return_value=alive)
    module.async_check = module_alive
    return c, module_alive


def test_periodic_check_does_not_poll_a_frame_already_online(coordinator_module):
    c, check = _probe_coordinator(coordinator_module, method="icmp", alive=True, online=True)
    asyncio.run(c._async_probe(refresh_if_online=False))
    check.assert_awaited_once_with("icmp", "frame")
    c.async_request_refresh.assert_not_awaited()
    c.client.get_battery.assert_not_awaited()


def test_check_that_finds_an_offline_frame_refreshes_it(coordinator_module):
    c, _ = _probe_coordinator(coordinator_module, method="tcp", alive=True, online=False)
    asyncio.run(c._async_probe(refresh_if_online=False))
    c.async_set_frame_online.assert_called_once_with(True, reset_failures=False)
    c.async_request_refresh.assert_awaited_once()


def test_one_missed_check_does_not_mark_the_frame_offline(coordinator_module):
    c, _ = _probe_coordinator(coordinator_module, method="icmp", alive=False, online=True)
    asyncio.run(c._async_probe(refresh_if_online=False))
    assert c.frame_online is True
    asyncio.run(c._async_probe(refresh_if_online=False))
    assert c.frame_online is False


def test_a_reply_resets_the_miss_counter(coordinator_module):
    c, check = _probe_coordinator(coordinator_module, method="icmp", alive=False, online=True)
    asyncio.run(c._async_probe(refresh_if_online=False))
    check.return_value = True
    asyncio.run(c._async_probe(refresh_if_online=False))
    check.return_value = False
    asyncio.run(c._async_probe(refresh_if_online=False))
    assert c.frame_online is True


def test_unavailable_check_falls_back_to_http_with_one_warning(coordinator_module, caplog):
    c, check = _probe_coordinator(coordinator_module, method="icmp", alive=True, online=False)
    check.side_effect = coordinator_module.LivelinessUnavailable("needs root")
    caplog.set_level("WARNING")
    asyncio.run(c._async_probe())
    asyncio.run(c._async_probe())
    assert c.client.get_battery.await_count == 2
    assert sum("cannot run" in r.message for r in caplog.records) == 1


def test_http_method_keeps_the_original_behaviour(coordinator_module):
    c, check = _probe_coordinator(coordinator_module, method="http", alive=True, online=True)
    asyncio.run(c._async_probe())
    check.assert_not_awaited()
    c.client.get_battery.assert_awaited_once()
    c.async_request_refresh.assert_awaited_once()


def test_http_failure_marks_offline_immediately(coordinator_module):
    c, _ = _probe_coordinator(coordinator_module, method="http", alive=True, online=True)
    c.client.get_battery.side_effect = coordinator_module.FraimicError("down")
    asyncio.run(c._async_probe())
    assert c.frame_online is False


def test_icmp_is_the_default_liveliness_check():
    const = load("const")
    assert const.DEFAULT_LIVELINESS_CHECK == const.LIVELINESS_ICMP


def test_background_check_without_icmp_never_falls_back_to_http(coordinator_module, caplog):
    c, check = _probe_coordinator(coordinator_module, method="icmp", alive=True, online=False)
    check.side_effect = coordinator_module.LivelinessUnavailable("needs root")
    caplog.set_level("WARNING")
    asyncio.run(c._async_probe(refresh_if_online=False))
    asyncio.run(c._async_probe(refresh_if_online=False))
    c.client.get_battery.assert_not_awaited()
    c.async_request_refresh.assert_not_awaited()
    c.async_set_frame_online.assert_not_called()
    assert sum("cannot run" in r.message for r in caplog.records) == 1


def _tick_coordinator(module, *, online, misses=0, last=0.0, options=None):
    c, _ = _probe_coordinator(module, method="icmp", alive=True, online=online)
    c.config_entry.options.update(options or {})
    c._liveliness_misses = misses
    c._last_liveliness_check = last
    c._async_probe = AsyncMock()
    return c


def test_intervals_default_to_60_offline_and_300_online():
    const = load("const")
    assert const.DEFAULT_LIVELINESS_INTERVAL == 60
    assert const.DEFAULT_LIVELINESS_ONLINE_INTERVAL == 300


def test_offline_frame_is_checked_on_every_tick(coordinator_module):
    import time

    c = _tick_coordinator(coordinator_module, online=False, last=time.monotonic())
    asyncio.run(c._async_liveliness_tick(None))
    c._async_probe.assert_not_awaited()
    c._last_liveliness_check = time.monotonic() - 61
    asyncio.run(c._async_liveliness_tick(None))
    c._async_probe.assert_awaited_once_with(refresh_if_online=False)


def test_online_frame_is_only_checked_after_the_online_interval(coordinator_module):
    import time

    c = _tick_coordinator(coordinator_module, online=True, last=time.monotonic())
    asyncio.run(c._async_liveliness_tick(None))
    c._async_probe.assert_not_awaited()
    c._last_liveliness_check = time.monotonic() - 301
    asyncio.run(c._async_liveliness_tick(None))
    c._async_probe.assert_awaited_once_with(refresh_if_online=False)


def test_a_missed_check_is_rechecked_on_the_next_short_tick(coordinator_module):
    import time

    c = _tick_coordinator(
        coordinator_module, online=True, misses=1, last=time.monotonic() - 61
    )
    asyncio.run(c._async_liveliness_tick(None))
    c._async_probe.assert_awaited_once_with(refresh_if_online=False)


def test_short_online_interval_is_not_held_back_by_a_long_offline_one(coordinator_module):
    import time

    options = {
        coordinator_module.CONF_LIVELINESS_INTERVAL: 3600,
        coordinator_module.CONF_LIVELINESS_ONLINE_INTERVAL: 60,
    }
    c = _tick_coordinator(
        coordinator_module, online=True, last=time.monotonic() - 61, options=options
    )
    assert c._liveliness_offline_interval == 3600
    assert c._liveliness_online_interval == 60
    asyncio.run(c._async_liveliness_tick(None))
    c._async_probe.assert_awaited_once_with(refresh_if_online=False)


def test_ping_on_an_online_frame_counts_as_contact_without_http(coordinator_module):
    c, _ = _probe_coordinator(coordinator_module, method="icmp", alive=True, online=True)
    asyncio.run(c._async_probe(refresh_if_online=False))
    c._async_contact_seen.assert_called_once_with(reset_failures=False)
    assert c._last_seen is not None
    # A ping is not an HTTP response: native wakes read this timestamp.
    assert c.client.last_response is None
    c.client.get_battery.assert_not_awaited()
    c.async_request_refresh.assert_not_awaited()


def test_background_misses_on_an_offline_frame_publish_nothing(coordinator_module):
    c, _ = _probe_coordinator(coordinator_module, method="icmp", alive=False, online=False)
    for _ in range(4):
        asyncio.run(c._async_probe(refresh_if_online=False))
    c.async_set_frame_online.assert_not_called()
    c.async_set_updated_data.assert_not_called()


def test_split_host_port():
    mod = load("liveliness")
    assert mod.split_host_port("frame.local") == ("frame.local", None)
    assert mod.split_host_port("10.0.0.5:8080") == ("10.0.0.5", 8080)
    assert mod.split_host_port("[fe80::1]:8080") == ("fe80::1", 8080)
    assert mod.split_host_port("fe80::1") == ("fe80::1", None)
    assert mod.split_host_port("[fe80::1]") == ("fe80::1", None)


def test_check_passes_only_the_host_to_icmp_and_the_port_to_tcp(monkeypatch):
    mod = load("liveliness")
    seen = {}

    async def icmp(host, *_a, **_k):
        seen["icmp"] = host
        return True

    async def tcp(host, port, *_a, **_k):
        seen["tcp"] = (host, port)
        return True

    monkeypatch.setattr(mod, "async_icmp_alive", icmp)
    monkeypatch.setattr(mod, "async_tcp_alive", tcp)
    asyncio.run(mod.async_check("icmp", "10.0.0.5:8080"))
    asyncio.run(mod.async_check("tcp", "10.0.0.5:8080"))
    asyncio.run(mod.async_check("tcp", "10.0.0.5"))
    assert seen["icmp"] == "10.0.0.5"
    assert seen["tcp"] == ("10.0.0.5", 80)


def test_ping_replies_keep_the_http_failure_streak(coordinator_module):
    # Real coordinator methods: an ICMP-only host must not hide failed polls
    # from IP-change rediscovery.
    c, _ = _probe_coordinator(coordinator_module, method="icmp", alive=True, online=True)
    cls = coordinator_module.FraimicDataUpdateCoordinator
    c._consecutive_failures = 2
    c._expected_asleep = True
    c.hass = object()
    c.async_update_listeners = Mock()
    c.config_entry.async_create_task = Mock()
    c._async_save_cache = AsyncMock()
    cls.async_set_frame_online(c, True, reset_failures=False)
    assert c._consecutive_failures == 2
    assert c._expected_asleep is False
    cls.async_set_frame_online(c, True)
    assert c._consecutive_failures == 0
