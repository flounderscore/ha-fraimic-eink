"""Lightweight "is the frame reachable?" checks that avoid the frame's HTTP API.

The frame's HTTP handlers record activity, which can postpone its idle sleep
(see ``docs/firmware``). These checks give the integration other ways to notice
that a sleeping frame has woken up:

``tcp``
    Open and immediately close a TCP connection to the frame's web port. Needs
    no privileges. The firmware may still count the accepted connection as
    activity, so this can keep the frame from sleeping automatically.
``icmp``
    Send one ICMP echo request (ping) using ``icmplib``. Needs privileges: raw
    sockets (root / ``CAP_NET_RAW``) or a kernel that allows unprivileged ICMP
    datagram sockets for the user. Home Assistant OS runs as root, so it works
    there; many containers and some hosts do not allow it.

This module has no Home Assistant imports so it stays cheap to unit-test.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from .const import (
    LIVELINESS_ICMP,
    LIVELINESS_PROBE_TIMEOUT,
    LIVELINESS_TCP,
    LIVELINESS_TCP_PORT,
)

_LOGGER = logging.getLogger(__name__)


class LivelinessUnavailable(Exception):
    """The chosen check cannot run on this system (not that the frame is down)."""


async def async_tcp_alive(
    host: str,
    port: int = LIVELINESS_TCP_PORT,
    timeout: float = LIVELINESS_PROBE_TIMEOUT,
) -> bool:
    """Return True when a TCP connection to ``host:port`` is accepted."""
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout
        )
    except (TimeoutError, OSError):
        return False
    writer.close()
    with contextlib.suppress(OSError, asyncio.CancelledError):
        await writer.wait_closed()
    return True


async def async_icmp_alive(
    host: str, timeout: float = LIVELINESS_PROBE_TIMEOUT
) -> bool:
    """Return True when ``host`` answers one ICMP echo request.

    Raises ``LivelinessUnavailable`` when ICMP cannot be used here (the
    ``icmplib`` package is missing or the process may not open an ICMP socket).
    """
    try:
        from icmplib import (
            ICMPLibError,
            SocketPermissionError,
            async_ping,
        )
    except ImportError as err:
        raise LivelinessUnavailable("the icmplib package is not installed") from err

    async def ping(privileged: bool) -> bool:
        result = await async_ping(
            host, count=1, timeout=timeout, privileged=privileged
        )
        return bool(result.is_alive)

    try:
        # Unprivileged ICMP datagram sockets first; raw sockets only if needed.
        try:
            return await ping(False)
        except SocketPermissionError:
            return await ping(True)
    except SocketPermissionError as err:
        raise LivelinessUnavailable(
            "ICMP needs elevated privileges (root/CAP_NET_RAW, or a kernel that "
            "allows unprivileged ICMP sockets for this user)"
        ) from err
    except ICMPLibError:
        # Name lookup failure, unreachable network, and similar: not alive.
        return False


def split_host_port(host: str) -> tuple[str, int | None]:
    """Split a configured ``host``, ``host:port`` or ``[v6]:port`` value.

    A bare IPv6 literal (two or more colons, no brackets) has no port.
    """
    host = host.strip()
    if host.startswith("["):
        name, _, rest = host[1:].partition("]")
        if rest.startswith(":") and rest[1:].isdigit():
            return name, int(rest[1:])
        return name, None
    if host.count(":") == 1:
        name, _, port = host.partition(":")
        if port.isdigit():
            return name, int(port)
    return host, None


async def async_check(method: str, host: str) -> bool:
    """Run the check named ``method`` (``tcp`` or ``icmp``) against ``host``.

    ``host`` may carry a port (``host:port``). ICMP has no ports, so it only
    uses the host name; TCP uses the configured port, defaulting to 80.
    """
    name, port = split_host_port(host)
    if method == LIVELINESS_TCP:
        return await async_tcp_alive(name, port or LIVELINESS_TCP_PORT)
    if method == LIVELINESS_ICMP:
        return await async_icmp_alive(name)
    raise ValueError(f"Unsupported liveliness check: {method}")
