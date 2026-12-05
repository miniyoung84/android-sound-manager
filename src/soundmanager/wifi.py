"""Connect to a phone over Wi-Fi with Android's wireless debugging (Android 11 and later).

Once connected, the phone works exactly as it does over USB. Pairing happens once per PC: the
phone shows a 6-digit code, and only a PC that knows it is trusted. The phone stops listening
when wireless debugging is turned off, when it leaves the Wi-Fi network, or when it restarts.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from . import adb
from .adb import AdbError, WifiService


@dataclass(frozen=True)
class WifiPhone:
    """A phone advertising wireless debugging on the network."""

    host: str
    pairing_port: int | None  # set while its "Pair device with pairing code" screen is open
    connect_port: int | None  # set while wireless debugging is on

    @property
    def label(self) -> str:
        return f"Phone at {self.host}" + (" (ready to pair)" if self.pairing_port else "")


def phones(services: list[WifiService]) -> list[WifiPhone]:
    """Group discovered services by phone address."""
    hosts: dict[str, dict[str, int]] = {}
    for s in services:
        hosts.setdefault(s.host, {}).setdefault(s.kind, s.port)
    return [WifiPhone(h, p.get("pairing"), p.get("connect")) for h, p in hosts.items()]


def find_phones() -> list[WifiPhone]:
    return phones(adb.wifi_services())


PAIRED_NO_ADDRESS = (
    "Paired! Now type the address shown on the phone's Wireless debugging screen (not the "
    "pairing pop-up) and press Connect, leaving the code empty."
)


def connect_phone(
    phone: WifiPhone | None,
    typed_address: str = "",
    code: str = "",
    discover: Callable[[], list[WifiPhone]] = find_phones,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Pair (if a *code* is given) and connect. Returns the adb serial of the connection.

    Pick a discovered *phone*, or pass *typed_address*: with a code it is the pairing address
    (shown on the pairing pop-up), without one the connect address (on the Wireless debugging
    screen).
    """
    code = code.strip()
    if phone is None:
        if not typed_address.strip():
            raise AdbError("Pick your phone, or type the address shown on it.")
        host, port = adb.parse_address(typed_address)
        if not code:
            return adb.connect(adb.format_address(host, port))
        adb.pair(adb.format_address(host, port), code)
        phone = WifiPhone(host, port, None)
    elif code:
        if phone.pairing_port is None:
            raise AdbError(
                "On the phone, tap “Pair device with pairing code”, then press Search again."
            )
        adb.pair(adb.format_address(phone.host, phone.pairing_port), code)

    port = phone.connect_port
    for _ in range(6):  # after pairing, the phone can take a moment to show up for connecting
        if port is not None:
            break
        sleep(1)
        fresh = next((p for p in discover() if p.host == phone.host), None)
        port = fresh.connect_port if fresh else None
    if port is None:
        if code:
            raise AdbError(PAIRED_NO_ADDRESS)
        raise AdbError("Turn on Wireless debugging on the phone, then press Search again.")
    return adb.connect(adb.format_address(phone.host, port))
