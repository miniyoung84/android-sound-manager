"""Wi-Fi (wireless debugging) pairing and connecting. adb itself is replaced; nothing goes on
the network. Addresses are documentation/private examples."""

import os

import pytest

from soundmanager import adb, wifi
from soundmanager.adb import AdbError, Device, WifiService


@pytest.fixture
def adb_calls(monkeypatch):
    """Record adb invocations and answer them like a phone that accepts code 123456."""
    calls = []

    def fake_run(args, timeout=60, input=None):
        calls.append(args)
        if args[0] == "pair":
            # The code is typed into adb's prompt, never put on its command line.
            assert len(args) == 2 and timeout
            if input != "123456\n":
                raise AdbError("Failed: Wrong password or connection was dropped.")
            return "Enter pairing code: Successfully paired to 192.168.1.20:37001 [guid=adb-XYZ]\n"
        if args[0] == "connect":
            return f"connected to {args[1]}\n"
        raise AssertionError(args)

    monkeypatch.setattr(adb, "_run", fake_run)
    return calls


# --------------------------------------------------------------------------- addresses


@pytest.mark.parametrize(
    "text,expected",
    [
        ("192.168.1.20:37001", ("192.168.1.20", 37001)),
        (" 10.0.0.5:5555 ", ("10.0.0.5", 5555)),
        ("172.16.4.2:1", ("172.16.4.2", 1)),
        ("[fe80::1%wlan0]:40000", ("fe80::1%wlan0", 40000)),
        ("[fd00::2]:40000", ("fd00::2", 40000)),
    ],
)
def test_parse_address_accepts_local_network(text, expected):
    assert adb.parse_address(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "8.8.8.8:5555",  # internet address
        "127.0.0.1:5555",  # this PC
        "0.0.0.0:5555",
        "192.168.1.20",  # no port
        "192.168.1.20:0",
        "192.168.1.20:70000",
        "phone.local:5555",  # names could resolve anywhere
        "192.168.1.20:5555 --foo",
        "-s 192.168.1.20:5555",
        "[2001:4860::8888]:5555",  # public IPv6
        "",
    ],
)
def test_parse_address_rejects_everything_else(text):
    with pytest.raises(AdbError):
        adb.parse_address(text)


def test_format_address_brackets_ipv6():
    assert adb.format_address("192.168.1.20", 5) == "192.168.1.20:5"
    assert adb.format_address("fd00::2", 5) == "[fd00::2]:5"


def test_wireless_serials():
    assert adb.is_wireless_serial("192.168.1.20:41234")
    assert adb.is_wireless_serial("adb-ABC123-xyz._adb-tls-connect._tcp")
    assert not adb.is_wireless_serial("R5XX00TEST1")
    assert not adb.is_wireless_serial("emulator-5554")


# --------------------------------------------------------------------------- discovery

MDNS = """List of discovered mdns services
adb-ABC123-xyz\t_adb-tls-pairing._tcp\t192.168.1.20:37001
adb-ABC123-xyz\t_adb-tls-connect._tcp\t192.168.1.20:41234
adb-OTHER-1\t_adb-tls-connect._tcp\t192.168.1.30:40000
evil\t_adb-tls-connect._tcp\t203.0.113.9:5555
evil2\t_adb-tls-pairing._tcp\t192.168.1.40:5555; rm -rf /
something else entirely
"""


def test_mdns_services_keep_only_valid_local_addresses():
    services = adb.parse_mdns_services(MDNS)
    assert services == [
        WifiService("pairing", "192.168.1.20", 37001),
        WifiService("connect", "192.168.1.20", 41234),
        WifiService("connect", "192.168.1.30", 40000),
    ]


def test_phones_group_services_by_address():
    found = wifi.phones(adb.parse_mdns_services(MDNS))
    assert found == [
        wifi.WifiPhone("192.168.1.20", 37001, 41234),
        wifi.WifiPhone("192.168.1.30", None, 40000),
    ]
    assert found[0].label == "Phone at 192.168.1.20 (ready to pair)"
    assert "ABC123" not in found[0].label  # the phone's serial number is never shown


# --------------------------------------------------------------------------- pair / connect


def test_pair_then_connect_a_discovered_phone(adb_calls):
    phone = wifi.WifiPhone("192.168.1.20", 37001, 41234)
    serial = wifi.connect_phone(phone, code="123456", sleep=lambda s: None)
    assert serial == "192.168.1.20:41234"
    assert adb_calls == [
        ["pair", "192.168.1.20:37001"],
        ["connect", "192.168.1.20:41234"],
    ]


def test_wrong_code_says_so_and_never_echoes_it(adb_calls):
    phone = wifi.WifiPhone("192.168.1.20", 37001, 41234)
    with pytest.raises(AdbError) as info:
        wifi.connect_phone(phone, code="999999", sleep=lambda s: None)
    assert "rejected the pairing code" in str(info.value)
    assert "999999" not in str(info.value)
    assert [c[0] for c in adb_calls] == ["pair"]  # no connect attempt


@pytest.mark.parametrize("code", ["12345", "1234567", "12a456", "123 45"])
def test_bad_code_is_refused_before_calling_adb(adb_calls, code):
    with pytest.raises(AdbError, match="6 digits"):
        adb.pair("192.168.1.20:37001", code)
    assert adb_calls == []


def test_protocol_fault_after_pairing_is_not_an_error(monkeypatch):
    # adb on Windows sometimes reports this although the pairing worked; connecting decides.
    def fake_run(args, timeout=60, input=None):
        raise AdbError("error: protocol fault (couldn't read status message): No error")

    monkeypatch.setattr(adb, "_run", fake_run)
    adb.pair("192.168.1.20:37001", "123456")


def test_already_paired_connects_without_code(adb_calls):
    phone = wifi.WifiPhone("192.168.1.30", None, 40000)
    assert wifi.connect_phone(phone) == "192.168.1.30:40000"
    assert adb_calls == [["connect", "192.168.1.30:40000"]]


def test_code_needs_the_pairing_screen_open(adb_calls):
    phone = wifi.WifiPhone("192.168.1.30", None, 40000)
    with pytest.raises(AdbError, match="Pair device with pairing code"):
        wifi.connect_phone(phone, code="123456")
    assert adb_calls == []


def test_typed_pairing_address_then_finds_connect_port(adb_calls):
    later = [wifi.WifiPhone("192.168.1.20", None, 41234)]
    serial = wifi.connect_phone(
        None, "192.168.1.20:37001", "123456", discover=lambda: later, sleep=lambda s: None
    )
    assert serial == "192.168.1.20:41234"


def test_typed_pairing_address_without_discovery_asks_for_connect_address(adb_calls):
    with pytest.raises(AdbError) as info:
        wifi.connect_phone(
            None, "192.168.1.20:37001", "123456", discover=lambda: [], sleep=lambda s: None
        )
    assert str(info.value) == wifi.PAIRED_NO_ADDRESS
    assert [c[0] for c in adb_calls] == ["pair"]


def test_typed_connect_address(adb_calls):
    assert wifi.connect_phone(None, "192.168.1.20:41234") == "192.168.1.20:41234"


def test_typed_address_is_checked(adb_calls):
    with pytest.raises(AdbError):
        wifi.connect_phone(None, "8.8.8.8:5555")
    with pytest.raises(AdbError, match="Pick your phone"):
        wifi.connect_phone(None, "  ")
    assert adb_calls == []


def test_connect_failure_is_reported(monkeypatch):
    monkeypatch.setattr(
        adb, "_run", lambda args, timeout=60: "failed to connect to 192.168.1.20:41234\n"
    )
    with pytest.raises(AdbError, match="Couldn't connect"):
        adb.connect("192.168.1.20:41234")


def test_disconnect_only_wireless(monkeypatch):
    calls = []
    monkeypatch.setattr(adb, "_run", lambda args, timeout=60: calls.append(args) or "")
    adb.disconnect("192.168.1.20:41234")
    with pytest.raises(AdbError):
        adb.disconnect("R5XX00TEST1")
    assert calls == [["disconnect", "192.168.1.20:41234"]]


# --------------------------------------------------------------------------- one phone, two links


def test_same_phone_over_usb_and_wifi_is_listed_once(monkeypatch):
    def fake_run(args, timeout=60):
        if args == ["devices", "-l"]:
            return (
                "List of devices attached\n"
                "192.168.1.20:41234 device product:p model:SM_X1 device:d transport_id:2\n"
                "R5XX00TEST1 device product:p model:SM_X1 device:d transport_id:1\n"
                "192.168.1.30:40000 device product:q model:Other device:e transport_id:3\n"
            )
        if args[:2] == ["-s", "192.168.1.20:41234"] or args[:2] == ["-s", "R5XX00TEST1"]:
            return "R5XX00TEST1\n"
        if args[:2] == ["-s", "192.168.1.30:40000"]:
            return "OTHER9\n"
        raise AssertionError(args)

    monkeypatch.setattr(adb, "_run", fake_run)
    monkeypatch.setattr(adb, "_phone_ids", {})
    devices = adb.list_devices()
    assert [(d.serial, d.key) for d in devices] == [
        ("R5XX00TEST1", "R5XX00TEST1"),  # USB preferred
        ("192.168.1.30:40000", "OTHER9"),
    ]


def test_wifi_takes_over_when_usb_unplugged():
    usb = Device("R5XX00TEST1", "device", "SM_X1", phone_id="R5XX00TEST1")
    air = Device("192.168.1.20:41234", "device", "SM_X1", phone_id="R5XX00TEST1")
    assert adb.merge_transports([air, usb]) == [usb]
    assert adb.merge_transports([air]) == [air]
    # Phones that aren't ready are always shown, so their state can be explained.
    waiting = Device("192.168.1.20:41234", "offline")
    assert adb.merge_transports([usb, waiting]) == [usb, waiting]


def test_odd_serial_number_falls_back_to_adb_serial(monkeypatch):
    monkeypatch.setattr(adb, "_phone_ids", {})
    monkeypatch.setattr(adb, "_run", lambda args, timeout=60: "bad id; with spaces\n")
    assert adb._phone_id("192.168.1.20:41234") == "192.168.1.20:41234"


def test_pairing_code_goes_to_adbs_prompt_not_its_command_line(monkeypatch):
    import subprocess

    seen = {}

    def fake_subprocess_run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        out = b"Enter pairing code: Successfully paired to 192.168.1.20:37001\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=b"")

    monkeypatch.setattr(adb, "find_tool", lambda name: "adb")
    monkeypatch.setattr(adb.subprocess, "run", fake_subprocess_run)
    adb.pair("192.168.1.20:37001", "123456")
    assert seen["cmd"] == ["adb", "pair", "192.168.1.20:37001"]  # other programs can see this
    # One line, ended the way this platform ends lines (as adb's prompt reads it).
    assert seen["input"] == ("123456" + os.linesep).encode() and "stdin" not in seen
    assert seen["timeout"] == 30
