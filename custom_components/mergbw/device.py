"""BLE connection handling for a MeRGBW light."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    establish_connection,
)

from . import protocol
from .const import (
    CONNECT_ATTEMPTS,
    NOTIFY_CHAR_UUID,
    STATUS_TIMEOUT_SECONDS,
    WRITE_CHAR_UUID,
    WRITE_TIMEOUT_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

# Commands where only the most recent value matters (e.g. dragging the
# color wheel). Older queued frames of the same command are dropped.
_LATEST_WINS = {protocol.CMD_COLOR, protocol.CMD_BRIGHTNESS}


@dataclass
class LightState:
    is_on: bool = False
    brightness: int = 100  # percent
    rgb: tuple[int, int, int] = field(default=(255, 255, 255))


class MeRGBWDevice:
    """One MeRGBW light.

    Commands are written without waiting for the device's reply; only the
    status query waits for an answer. The connection is kept open and closed
    after ``idle_timeout`` seconds without traffic (0 = keep forever).
    """

    def __init__(
        self,
        ble_device: BLEDevice,
        profile: str,
        idle_timeout: int,
        last_seen: Callable[[], float | None],
    ) -> None:
        self._ble_device = ble_device
        # Monotonic time of the last advertisement (None = never seen).
        self._last_seen = last_seen
        self.profile = profile
        self._idle_timeout = idle_timeout
        self._client: BleakClientWithServiceCache | None = None
        self._lock = asyncio.Lock()
        self._status_future: asyncio.Future[bytes] | None = None
        self._latest: dict[int, bytes] = {}
        self._idle_timer: asyncio.TimerHandle | None = None
        self._idle_task: asyncio.Task | None = None
        self._reconnect_task: asyncio.Task | None = None
        # Set whenever the device advertises. A connected device does not
        # advertise, so an advertisement means "connectable right now".
        self._advertised = asyncio.Event()
        # Incremented per connection, so a late disconnect callback of an old
        # connection is recognised without relying on object identity.
        self._conn_id = 0
        self._closing = False
        self._listeners: list[Callable[[], None]] = []
        self.state = LightState()
        # Whether HA currently receives advertisements (False after HA
        # reported the device unavailable, True again on the next advert).
        self.present = True
        # Log "unreachable" only once, and "reachable again" once after that.
        self._unreachable_logged = False
        self.last_error: str | None = None

    # ----------------------------------------------------------------- public

    @property
    def address(self) -> str:
        return self._ble_device.address

    @property
    def name(self) -> str:
        return self._ble_device.name or self._ble_device.address

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def keeps_connection(self) -> bool:
        return self._idle_timeout == 0

    def on_advertisement(self, ble_device: BLEDevice) -> None:
        """The device advertised: it is not connected and can be reached."""
        self._ble_device = ble_device
        self._advertised.set()
        self.set_present(True)
        if not self.is_connected:
            self.start_keepalive()

    def set_present(self, present: bool) -> None:
        """Called when advertisements stop (HA's unavailable tracking) or resume."""
        if present != self.present:
            self.present = present
            self._notify()

    def diagnostics(self) -> dict:
        details = self._ble_device.details
        return {
            "name": self.name,
            "profile": self.profile,
            "idle_timeout": self._idle_timeout,
            "connected": self.is_connected,
            "present": self.present,
            "reconnect_running": self._reconnect_task is not None and not self._reconnect_task.done(),
            "last_error": self.last_error,
            "last_advert_source": details.get("source") if isinstance(details, dict) else None,
            "state": {
                "is_on": self.state.is_on,
                "brightness_percent": self.state.brightness,
                "rgb": self.state.rgb,
            },
        }

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Called whenever a status notification changed the state."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def update(self) -> None:
        # The reply is applied to self.state in _on_notify.
        await self._send(protocol.status_query(), wait_reply=True)

    async def poll(self) -> None:
        """Periodic status query.

        With a kept connection, polling never connects by itself: that is
        the job of the advertisement-driven reconnect loop.
        """
        if self.keeps_connection and not self.is_connected:
            return
        await self.update()

    async def turn_on(self) -> None:
        await self._send(protocol.power(True))
        self.state.is_on = True

    async def turn_off(self) -> None:
        await self._send(protocol.power(False))
        self.state.is_on = False

    async def set_rgb(self, red: int, green: int, blue: int) -> None:
        self.state.rgb = (red, green, blue)
        await self._send(protocol.color(self.profile, red, green, blue))

    async def set_brightness(self, percent: int) -> None:
        percent = max(1, min(100, percent))
        self.state.brightness = percent
        await self._send(protocol.brightness(self.profile, percent))

    async def stop(self) -> None:
        self._closing = True
        self._cancel_idle_timer()
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
        async with self._lock:
            await self._disconnect()

    def start_keepalive(self) -> None:
        """Connect in the background and keep reconnecting when the link drops.

        Only used when the connection is kept open (idle timeout 0). Commands
        then find an already open connection instead of having to connect,
        which is the slow and unreliable part through proxies.
        """
        if self._idle_timeout > 0 or self._closing:
            return
        if self._reconnect_task is None or self._reconnect_task.done():
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_loop())

    async def _reconnect_loop(self) -> None:
        """Reconnect, but only after the device was seen advertising.

        Blind retries while the device is unreachable (off, out of range or
        still linked to someone else) only block proxy slots and can leave
        half-open connections on the proxy.
        """
        backoff = iter((2, 5, 10, *([30] * 100000)))
        since: float | None = None  # first attempt may use the known advert
        while True:
            await self._wait_for_advertisement(since)
            if self._closing:
                return
            since = time.monotonic()
            async with self._lock:
                if self.is_connected:
                    return
                try:
                    await self._connect()
                    break
                except (*BLEAK_RETRY_EXCEPTIONS, TimeoutError) as err:
                    self._log_unreachable(err)
                    await self._disconnect()
            await asyncio.sleep(next(backoff))
        # Connected: fetch the current state right away.
        try:
            await self.update()
        except (*BLEAK_RETRY_EXCEPTIONS, TimeoutError) as err:
            _LOGGER.debug("%s: status after connect failed: %s", self.name, err)
        self._notify()

    async def _wait_for_advertisement(self, since: float | None) -> None:
        """Wait until the device advertised after ``since`` (monotonic time).

        HA does not call advertisement callbacks for unchanged adverts, so
        the event is only a fast path; the last-seen time is authoritative.
        """
        logged = False
        while not self._closing:
            seen = self._last_seen()
            if seen is not None and (since is None or seen > since):
                return
            if not logged:
                _LOGGER.debug("%s: waiting for an advertisement before connecting", self.name)
                logged = True
            self._advertised.clear()
            try:
                await asyncio.wait_for(self._advertised.wait(), 5)
            except TimeoutError:
                pass

    # --------------------------------------------------------------- internal

    async def _send(self, frame: bytes, wait_reply: bool = False) -> bytes | None:
        """Write a frame; for status queries also wait for the reply.

        A fresh connection gets no extra retry (establish_connection already
        retries). A write on a reused, possibly stale connection is retried
        once with a new connection.
        """
        cmd = frame[1]
        if cmd in _LATEST_WINS:
            self._latest[cmd] = frame
        async with self._lock:
            if cmd in _LATEST_WINS and self._latest.get(cmd) is not frame:
                _LOGGER.debug("%s: skip outdated %s", self.name, frame.hex(" "))
                return None
            if self._client is not None and not self._client.is_connected:
                await self._disconnect()  # link dropped without a callback
            if self.is_connected:
                try:
                    return await self._write(frame, wait_reply)
                except (*BLEAK_RETRY_EXCEPTIONS, TimeoutError) as err:
                    _LOGGER.debug("%s: write on existing connection failed: %s", self.name, err)
                    await self._disconnect()
            try:
                await self._connect()
                return await self._write(frame, wait_reply)
            except (*BLEAK_RETRY_EXCEPTIONS, TimeoutError) as err:
                self._log_unreachable(err)
                await self._disconnect()
                self.start_keepalive()
                raise BleakError(str(err)) from err

    async def _connect(self) -> None:
        details = self._ble_device.details
        source = details.get("source") if isinstance(details, dict) else None
        _LOGGER.debug("%s: connecting (last advertisement via %s)", self.name, source or "local adapter")
        started = asyncio.get_running_loop().time()
        self._conn_id += 1
        conn_id = self._conn_id
        client = await establish_connection(
            BleakClientWithServiceCache,
            self._ble_device,
            self.name,
            disconnected_callback=lambda _client: self._on_disconnected(conn_id),
            max_attempts=CONNECT_ATTEMPTS,
            ble_device_callback=lambda: self._ble_device,
        )
        _LOGGER.debug("%s: connected in %.1fs", self.name, asyncio.get_running_loop().time() - started)
        try:
            await asyncio.wait_for(
                client.start_notify(NOTIFY_CHAR_UUID, self._on_notify), WRITE_TIMEOUT_SECONDS
            )
        except (BleakError, TimeoutError):
            await client.disconnect()
            raise
        self._client = client
        self.last_error = None
        if self._unreachable_logged:
            _LOGGER.info("%s is reachable again", self.name)
            self._unreachable_logged = False
        # The app syncs the lamp clock on every connect; do the same.
        await self._write(protocol.time_sync(datetime.now()), wait_reply=False)

    async def _write(self, frame: bytes, wait_reply: bool) -> bytes | None:
        assert self._client is not None
        self._reset_idle_timer()
        loop = asyncio.get_running_loop()
        if wait_reply:
            self._status_future = loop.create_future()
        try:
            _LOGGER.debug("%s: TX %s", self.name, frame.hex(" "))
            await asyncio.wait_for(
                self._client.write_gatt_char(WRITE_CHAR_UUID, frame, response=False),
                WRITE_TIMEOUT_SECONDS,
            )
            if not wait_reply:
                return None
            try:
                return await asyncio.wait_for(self._status_future, STATUS_TIMEOUT_SECONDS)
            except TimeoutError:
                _LOGGER.debug("%s: no status reply", self.name)
                return None
        finally:
            if wait_reply:
                self._status_future = None

    def _on_notify(self, _char, data: bytearray) -> None:
        _LOGGER.debug("%s: RX %s", self.name, bytes(data).hex(" "))
        parsed = protocol.parse_reply(bytes(data))
        if parsed is None:
            return
        cmd, payload = parsed
        if cmd != protocol.CMD_STATUS:
            return
        fut = self._status_future
        if fut is not None and not fut.done():
            fut.set_result(payload)
        else:
            # Unsolicited status, e.g. after the button on the device was pressed.
            _LOGGER.debug("%s: unsolicited status", self.name)
        if status := protocol.parse_status(self.profile, payload):
            changed = status.is_on != self.state.is_on or (
                status.brightness is not None and status.brightness != self.state.brightness
            )
            self.state.is_on = status.is_on
            if status.brightness is not None:
                self.state.brightness = status.brightness
            if changed:
                for listener in list(self._listeners):
                    listener()

    def _on_disconnected(self, conn_id: int) -> None:
        if conn_id != self._conn_id or self._client is None:
            return  # an old connection, or one we closed ourselves
        _LOGGER.debug("%s: connection lost", self.name)
        self._client = None
        self._cancel_idle_timer()
        self._notify()
        self.start_keepalive()

    def _log_unreachable(self, err: Exception) -> None:
        """Warn once when the device becomes unreachable, then only debug."""
        self.last_error = str(err)
        if self._unreachable_logged:
            _LOGGER.debug("%s: still unreachable: %s", self.name, err)
        else:
            _LOGGER.warning("%s is unreachable: %s", self.name, err)
            self._unreachable_logged = True

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def _disconnect(self) -> None:
        self._conn_id += 1  # ignore the callback of this intentional disconnect
        self._cancel_idle_timer()
        client, self._client = self._client, None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), WRITE_TIMEOUT_SECONDS)
            except (BleakError, TimeoutError) as err:
                _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    def _reset_idle_timer(self) -> None:
        self._cancel_idle_timer()
        if self._idle_timeout > 0:
            loop = asyncio.get_running_loop()
            self._idle_timer = loop.call_later(self._idle_timeout, self._on_idle)

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _on_idle(self) -> None:
        self._idle_timer = None
        self._idle_task = asyncio.get_running_loop().create_task(self._idle_disconnect())

    async def _idle_disconnect(self) -> None:
        async with self._lock:
            _LOGGER.debug("%s: idle, disconnecting", self.name)
            await self._disconnect()
