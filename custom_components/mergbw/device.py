"""BLE connection handling for a MeRGBW light."""

from __future__ import annotations

import asyncio
import logging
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
    IDLE_DISCONNECT_SECONDS,
    NOTIFY_CHAR_UUID,
    REPLY_TIMEOUT_SECONDS,
    WRITE_CHAR_UUID,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class LightState:
    is_on: bool = False
    brightness: int = 100  # percent
    rgb: tuple[int, int, int] = field(default=(255, 255, 255))


class MeRGBWDevice:
    """One MeRGBW light. Connects on demand and disconnects when idle."""

    def __init__(self, ble_device: BLEDevice, profile: str) -> None:
        self._ble_device = ble_device
        self.profile = profile
        self._client: BleakClientWithServiceCache | None = None
        self._lock = asyncio.Lock()
        self._pending: dict[int, asyncio.Future[bytes]] = {}
        self._idle_timer: asyncio.TimerHandle | None = None
        self._idle_task: asyncio.Task | None = None
        self.state = LightState()

    # ----------------------------------------------------------------- public

    @property
    def address(self) -> str:
        return self._ble_device.address

    @property
    def name(self) -> str:
        return self._ble_device.name or self._ble_device.address

    def set_ble_device(self, ble_device: BLEDevice) -> None:
        self._ble_device = ble_device

    async def update(self) -> None:
        reply = await self._send(protocol.status_query())
        if reply is not None and (status := protocol.parse_status(self.profile, reply)):
            self.state.is_on = status.is_on
            if status.brightness is not None:
                self.state.brightness = status.brightness

    async def turn_on(self) -> None:
        await self._send(protocol.power(True))
        self.state.is_on = True

    async def turn_off(self) -> None:
        await self._send(protocol.power(False))
        self.state.is_on = False

    async def set_rgb(self, red: int, green: int, blue: int) -> None:
        await self._send(protocol.color(self.profile, red, green, blue))
        self.state.rgb = (red, green, blue)

    async def set_brightness(self, percent: int) -> None:
        percent = max(1, min(100, percent))
        await self._send(protocol.brightness(self.profile, percent))
        self.state.brightness = percent

    async def stop(self) -> None:
        self._cancel_idle_timer()
        async with self._lock:
            await self._disconnect()

    # --------------------------------------------------------------- internal

    async def _send(self, frame: bytes) -> bytes | None:
        """Send a frame (one reconnect retry) and return the reply payload."""
        async with self._lock:
            for attempt in (1, 2):
                try:
                    await self._ensure_connected()
                    return await self._exchange(frame)
                except BLEAK_RETRY_EXCEPTIONS as err:
                    _LOGGER.debug("%s: send failed (attempt %s): %s", self.name, attempt, err)
                    await self._disconnect()
                    if attempt == 2:
                        raise
            return None

    async def _ensure_connected(self) -> None:
        if self._client is not None and self._client.is_connected:
            self._reset_idle_timer()
            return
        _LOGGER.debug("%s: connecting", self.name)
        client = await establish_connection(
            BleakClientWithServiceCache,
            self._ble_device,
            self.name,
            disconnected_callback=self._on_disconnected,
            ble_device_callback=lambda: self._ble_device,
        )
        try:
            await client.start_notify(NOTIFY_CHAR_UUID, self._on_notify)
        except BleakError:
            await client.disconnect()
            raise
        self._client = client
        self._reset_idle_timer()
        # The app syncs the lamp clock on every connect; do the same.
        await self._exchange(protocol.time_sync(datetime.now()))

    async def _exchange(self, frame: bytes) -> bytes | None:
        assert self._client is not None
        cmd = frame[1]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bytes] = loop.create_future()
        self._pending[cmd] = fut
        try:
            _LOGGER.debug("%s: TX %s", self.name, frame.hex(" "))
            await self._client.write_gatt_char(WRITE_CHAR_UUID, frame, response=False)
            return await asyncio.wait_for(fut, REPLY_TIMEOUT_SECONDS)
        except TimeoutError:
            _LOGGER.debug("%s: no reply for cmd 0x%02x", self.name, cmd)
            return None
        finally:
            self._pending.pop(cmd, None)

    def _on_notify(self, _char, data: bytearray) -> None:
        _LOGGER.debug("%s: RX %s", self.name, bytes(data).hex(" "))
        parsed = protocol.parse_reply(bytes(data))
        if parsed is None:
            return
        cmd, payload = parsed
        if (fut := self._pending.get(cmd)) and not fut.done():
            fut.set_result(payload)

    def _on_disconnected(self, _client) -> None:
        _LOGGER.debug("%s: disconnected", self.name)
        self._client = None
        self._cancel_idle_timer()

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.disconnect()
            except BleakError as err:
                _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    def _reset_idle_timer(self) -> None:
        self._cancel_idle_timer()
        loop = asyncio.get_running_loop()
        self._idle_timer = loop.call_later(IDLE_DISCONNECT_SECONDS, self._on_idle)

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
