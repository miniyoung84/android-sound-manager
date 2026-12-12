"""Thin wrapper around the `adb` command line for talking to a USB/Wi-Fi connected phone."""

from __future__ import annotations

import contextlib
import ipaddress
import os
import posixpath
import re
import secrets
import shlex
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from .tools import find_tool

# Shared storage folders that Android's (and Samsung's) sound pickers scan.
SOUND_FOLDERS: dict[str, str] = {
    "Ringtones": "/sdcard/Ringtones",
    "Notifications": "/sdcard/Notifications",
    "Alarms": "/sdcard/Alarms",
}

# Uploads land under a hidden temporary name first and are renamed into place only once the
# whole file has arrived, so an unplugged cable never leaves a half-written sound behind.
PARTIAL_SUFFIX = ".asm-part"

STORAGE_ROOT = "/storage/emulated/0"

# Sounds may be organized in subfolders (e.g. Notifications/SpongeBob/x.ogg), at most this many
# levels deep. Android's sound pickers still find them: the media scanner marks any file under a
# "Notifications" folder as a notification sound, and likewise for Ringtones and Alarms.
MAX_SUBFOLDER_DEPTH = 3


def to_storage_path(remote: str) -> str:
    """/sdcard/... -> /storage/emulated/0/... (the form MediaStore uses in _data)."""
    if remote.startswith("/sdcard/"):
        return STORAGE_ROOT + remote[len("/sdcard") :]
    return remote


# Errors from the adb program itself that mean the phone went away (unplugged, rebooted, USB
# debugging revoked, Wi-Fi dropped). Only adb's own messages count: they start with "adb:" or
# "error:" (lower case), unlike output from a command on the phone ("sh: cmd: ... not found").
_ADB_PREFIX = r"^(?:adb: |error: |failed to get feature set: )+"
_DISCONNECT_RE = re.compile(
    "|".join(
        (
            _ADB_PREFIX + r".*(?i:device '[^']*' not found|device not found|device offline"
            r"|device unauthorized|device still authorizing|no devices/emulators found"
            r"|protocol fault|connection reset|broken pipe)",
            _ADB_PREFIX + r"(?:.*: )?closed\.?$",
            # Raised by _run below when adb hangs or is cut off.
            r"^adb timed out \(",
            r"^The connection to the phone was interrupted\.",
        )
    ),
    re.MULTILINE,
)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")


class AdbError(RuntimeError):
    pass


def is_disconnect_error(exc: BaseException) -> bool:
    """True when adb itself reports the phone is gone, never for a phone-side command's error."""
    return isinstance(exc, AdbError) and _DISCONNECT_RE.search(str(exc)) is not None


def valid_subfolder(subfolder: str) -> bool:
    """A subfolder path inside a sound folder, like `SpongeBob` or `Games/Zelda` ("" = none).

    At most MAX_SUBFOLDER_DEPTH levels, each a plain visible name (so no `..`, no hidden
    folders, no control or invisible formatting characters)."""
    if subfolder == "":
        return True
    parts = subfolder.split("/")
    return len(parts) <= MAX_SUBFOLDER_DEPTH and all(valid_phone_file_name(p) for p in parts)


def split_sound_path(remote: str) -> tuple[str, str, str] | None:
    """(sound folder, subfolder, file name) for a file inside one of SOUND_FOLDERS, else None.

    `/sdcard/Ringtones/a.mp3` -> ("/sdcard/Ringtones", "", "a.mp3");
    `/sdcard/Ringtones/Games/a.mp3` -> ("/sdcard/Ringtones", "Games", "a.mp3").
    Paths with `..`, `.`, doubled slashes, hidden or too-deep subfolders are rejected.
    """
    if "\x00" in remote or "\n" in remote or posixpath.normpath(remote) != remote:
        return None
    for root in SOUND_FOLDERS.values():
        if remote.startswith(root + "/"):
            subfolder, _, name = remote[len(root) + 1 :].rpartition("/")
            if name and valid_subfolder(subfolder):
                return root, subfolder, name
    return None


def is_in_sound_folder(remote: str) -> bool:
    """True only for a file inside one of SOUND_FOLDERS or a valid subfolder of one (no `..`
    tricks, nothing hidden, at most MAX_SUBFOLDER_DEPTH folders deep)."""
    return split_sound_path(remote) is not None


# --------------------------------------------------------------------------- local file names

_WINDOWS_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
    # Windows also reserves these, superscript digits included.
    *(f"{d}{s}" for d in ("com", "lpt") for s in "\u00b9\u00b2\u00b3"),
    "conin$",
    "conout$",
}


def safe_local_name(name: str) -> str:
    """Make a phone file name safe to create on Windows.

    Android allows characters such as `\\` and `:` in names. On Windows `\\` is a path
    separator, so a phone file named `..\\..\\x.mp3` could otherwise escape the target folder.
    """
    cleaned = _WINDOWS_BAD.sub("_", name).strip(" .") or "sound"
    if cleaned.split(".", 1)[0].lower() in _WINDOWS_RESERVED:
        cleaned = "_" + cleaned
    return cleaned[:200]


# Text-direction controls: they can make a name display differently from what it is
# ("tone<U+202E>3pm.exe" shows as "toneexe.mp3"). Other invisible formatting characters are
# allowed, since names use them legitimately: the zero-width joiner (U+200D) inside family and
# profession emoji, soft hyphens, the tags in some flag emoji.
BIDI_CONTROLS = frozenset(
    [
        "\u061c",
        "\u200e",
        "\u200f",
        *map(chr, range(0x202A, 0x202F)),
        *map(chr, range(0x2066, 0x206A)),
    ]
)


# Control characters, and the Unicode line and paragraph separators (U+2028, U+2029), which
# also break lines in many places (including Python's str.splitlines()).
_CONTROL_CATEGORIES = frozenset(("Cc", "Zl", "Zp"))


def has_line_controls(text: str) -> bool:
    """True if *text* has control characters (newlines, tabs, ...) or line/paragraph separators."""
    return any(unicodedata.category(c) in _CONTROL_CATEGORIES for c in text)


def has_hidden_controls(text: str) -> bool:
    """True if *text* has control characters (newlines, tabs, ...), line or paragraph
    separators, or text-direction controls."""
    return any(c in BIDI_CONTROLS or unicodedata.category(c) in _CONTROL_CATEGORIES for c in text)


def valid_phone_file_name(name: str) -> bool:
    """A plain, visible file name for a sound folder: no paths, no control characters or
    text-direction controls (which can disguise a name), and no leading dot or trailing
    space/dot."""
    return (
        0 < len(name) <= 200
        and not name.startswith(".")
        and not name.endswith((" ", "."))
        and not any(c in name for c in "/\\")
        and not has_hidden_controls(name)
    )


# Invisible formatting characters that are left as they are when a name is shown: they are part
# of how emoji and some scripts are written (and change nothing else).
_SHOWN_AS_IS = frozenset(("\u200c", "\u200d"))  # zero-width non-joiner, zero-width joiner
_EMOJI_TAGS = range(0xE0020, 0xE0080)  # the tags in flag emoji like England's


def display_name(text: str) -> str:
    """*text* (a name from the phone) safe to show.

    Control and text-direction characters are replaced with "�" so they can't break lines
    or disguise the name. Other invisible formatting characters (allowed in names) are shown by
    their code, like "tone⟨U+200B⟩.mp3", so a name can't pass for another that looks the same;
    the joiners inside emoji and the tags of a flag emoji are left alone.
    """
    out: list[str] = []
    after_emoji = False  # inside an emoji, where tag characters are expected
    for c in text:
        if has_hidden_controls(c):
            out.append("\ufffd")
            after_emoji = False
        elif unicodedata.category(c) == "Cf" and c not in _SHOWN_AS_IS:
            if ord(c) in _EMOJI_TAGS and after_emoji:
                out.append(c)
            else:
                out.append(f"\u27e8U+{ord(c):04X}\u27e9")
                after_emoji = False
        else:
            out.append(c)
            after_emoji = unicodedata.category(c) == "So" or (c in _SHOWN_AS_IS and after_emoji)
    return "".join(out)


def name_key(name: str) -> str:
    """How the phone's storage compares names: ignoring case and Unicode spelling variants
    (an accented letter typed as one character or as a letter plus an accent mark)."""
    return unicodedata.normalize("NFC", name).casefold()


def unique_remote_name(name: str, existing: set[str]) -> str:
    """*name*, or `name (2).ext`, ... if a file with that name exists (compared like the phone's
    storage, see name_key). *existing* holds name_key() values."""
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    candidate, n = name, 2
    while name_key(candidate) in existing:
        candidate = f"{stem} ({n}){dot}{ext}"
        n += 1
    return candidate


def unique_path(path: Path) -> Path:
    """*path*, or `name (2).ext`, `name (3).ext`, ... if it already exists."""
    candidate, n = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


# --------------------------------------------------------------------------- data types


@dataclass(frozen=True)
class Device:
    serial: str  # how adb reaches the phone: a USB serial, or "ip:port" over Wi-Fi
    state: str  # "device", "unauthorized", "offline", ...
    model: str = ""
    product: str = ""
    phone_id: str = ""  # the phone's own serial number, the same over USB and Wi-Fi

    @property
    def ready(self) -> bool:
        return self.state == "device"

    @property
    def key(self) -> str:
        """Identifies the phone itself, whichever way it is connected. Anything that must follow
        the phone (undo, the crash-recovery journal) is keyed on this, never on `serial`: a
        Wi-Fi connection's address changes every time wireless debugging is turned on."""
        return self.phone_id or self.serial

    @property
    def wireless(self) -> bool:
        return is_wireless_serial(self.serial)

    @property
    def label(self) -> str:
        """What to call the phone on screen. Never its serial: over USB that is the phone's
        serial number, and over Wi-Fi adb's own connection name contains it too."""
        name = self.model.replace("_", " ")
        if not name:
            host = wireless_host(self.serial)
            name = f"Phone at {host}" if host else "Phone"
        return name if self.ready else f"{name} ({self.state})"


@dataclass(frozen=True)
class RemoteFile:
    path: str
    size: int
    mtime: int

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name

    @property
    def directory(self) -> str:
        return posixpath.dirname(self.path)

    @property
    def subfolder(self) -> str:
        """The subfolder inside its sound folder ("" when directly in it)."""
        parts = split_sound_path(self.path)
        return parts[1] if parts else ""


# --------------------------------------------------------------------------- adb plumbing


def _decode(data: bytes | str | None) -> str:
    """adb's output as text, exactly: a lone "\\r" (which can be part of a file name or a title)
    is kept, not turned into a line break as Python's text mode would. See output_lines."""
    if isinstance(data, str):
        return data
    return (data or b"").decode("utf-8", errors="replace")


def output_lines(output: str) -> list[str]:
    """The lines of adb output: split only at "\\n" (a "\\r" before it, from "\\r\\n", is
    dropped). str.splitlines() would also split at "\\r", "\\v", "\\f", "\\x1c"-"\\x1e",
    "\\x85", U+2028 and U+2029, all of which a name or title on the phone can contain, letting
    it pass for a line of its own."""
    return [line.removesuffix("\r") for line in output.split("\n")]


def _run(args: list[str], timeout: float = 60, input: str | None = None) -> str:
    """Run adb with *args*. *input* is sent to its standard input (else it gets none)."""
    cmd = [find_tool("adb"), *args]
    if input is not None:
        # As text mode sent it before: each "\n" as the platform's line ending.
        stdin = {"input": input.replace("\n", os.linesep).encode("utf-8")}
    else:
        stdin = {"stdin": subprocess.DEVNULL}
    try:
        # Read as bytes and decode here: text mode would turn a lone "\r" into "\n".
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=_NO_WINDOW,
            **stdin,
        )
    except subprocess.TimeoutExpired:
        # Name only the adb command: arguments can be private (a pairing code, a serial).
        what = args[2] if args[:1] == ["-s"] and len(args) > 2 else args[0] if args else ""
        raise AdbError(f"adb timed out ({what}).") from None
    if proc.returncode != 0:
        # Never put a shell command's output into the error: errors are logged and shown, and
        # that output can be private (notification text, contact names).
        is_shell = "shell" in args[:3]
        stderr, stdout = _decode(proc.stderr), _decode(proc.stdout)
        detail = (stderr if is_shell else (stderr or stdout)).strip()[:1000]
        if not detail:
            # adb itself killed or cut off reports -1 (4294967295 on Windows); anything else is
            # just the phone-side command failing quietly.
            interrupted = proc.returncode in (-1, 0xFFFFFFFF) or proc.returncode < 0
            detail = (
                "The connection to the phone was interrupted."
                if interrupted
                else f"A command on the phone failed (exit code {proc.returncode})."
            )
        raise AdbError(detail)
    return _decode(proc.stdout)


def parse_devices(output: str) -> list[Device]:
    """Parse the output of `adb devices -l`."""
    devices = []
    for line in output_lines(output):
        line = line.strip()
        if not line or line.startswith(("List of devices", "*")):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        extras = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        devices.append(
            Device(parts[0], parts[1], extras.get("model", ""), extras.get("product", ""))
        )
    return devices


def wireless_host(serial: str) -> str | None:
    """The IP address of an "ip:port" Wi-Fi connection, else None (including adb's own
    "adb-<serial>-..._adb-tls-connect._tcp" names, which contain the phone's serial number)."""
    m = re.fullmatch(r"\[([0-9A-Fa-f:.%\w-]+)\]:\d{1,5}|([0-9.]+):\d{1,5}", serial)
    return (m.group(1) or m.group(2)) if m else None


def is_wireless_serial(serial: str) -> bool:
    """True for adb's Wi-Fi connections: "192.168.1.5:41234", "[fe80::1]:41234", or the
    "adb-<id>._adb-tls-connect._tcp" names adb uses when it connects by itself."""
    return "._adb-tls-connect." in serial or re.fullmatch(r".+:\d{1,5}", serial) is not None


_PHONE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_phone_ids: dict[str, str] = {}  # adb serial -> phone's own serial number (this run only)


def _phone_id(serial: str) -> str:
    """The phone's own serial number (`ro.serialno`), cached per connection. Falls back to the
    adb serial if the phone doesn't say."""
    if serial not in _phone_ids:
        try:
            value = AdbDevice(serial).getprop("ro.serialno")
        except AdbError:
            return serial  # try again on the next poll
        _phone_ids[serial] = value if _PHONE_ID_RE.match(value) else serial
    return _phone_ids[serial]


def merge_transports(devices: list[Device]) -> list[Device]:
    """Show a phone connected over both USB and Wi-Fi once, using the USB connection (faster,
    and it keeps working if the Wi-Fi drops). Phones that aren't ready are always listed so their
    state ("unauthorized", ...) can be explained."""
    ordered = sorted(devices, key=lambda d: d.wireless)  # stable: USB entries first
    seen: set[str] = set()
    keep: set[int] = set()
    for d in ordered:
        if not d.ready or d.key not in seen:
            keep.add(id(d))
            if d.ready:
                seen.add(d.key)
    return [d for d in devices if id(d) in keep]


def list_devices() -> list[Device]:
    found = parse_devices(_run(["devices", "-l"], timeout=15))
    for stale in set(_phone_ids) - {d.serial for d in found}:
        del _phone_ids[stale]  # an address can be reused by another phone later
    found = [
        Device(d.serial, d.state, d.model, d.product, _phone_id(d.serial)) if d.ready else d
        for d in found
    ]
    return merge_transports(found)


# --------------------------------------------------------------------------- Wi-Fi debugging

_SERVICE_RE = re.compile(r"^(\S+)\s+(_adb-tls-(?:pairing|connect)\._tcp)\.?\s+(\S+)\s*$")


@dataclass(frozen=True)
class WifiService:
    kind: str  # "pairing" (the phone's "Pair with code" screen is open) or "connect"
    host: str
    port: int

    @property
    def address(self) -> str:
        return format_address(self.host, self.port)


def format_address(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


# Home/office network ranges (RFC 1918, link-local, IPv6 unique-local). Python's is_private
# also covers documentation and other special ranges, so the list is spelled out.
_LOCAL_NETWORKS = [
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    )
]


def parse_address(text: str) -> tuple[str, int]:
    """Check an "ip:port" the user typed (or a phone advertised on the network).

    Only local-network IP addresses are accepted: wireless debugging is for a phone on the same
    Wi-Fi, and refusing anything else means a typo can't send a pairing code somewhere else.
    """
    text = text.strip()
    m = re.fullmatch(r"\[([0-9A-Za-z:.%_-]+)\]:(\d{1,5})", text) or re.fullmatch(
        r"([0-9.]+):(\d{1,5})", text
    )
    if not m:
        raise AdbError("Enter the address as shown on the phone, like 192.168.1.20:37099.")
    host, port = m.group(1), int(m.group(2))
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise AdbError(f"{host} isn't an IP address.") from None
    if not any(ip in net for net in _LOCAL_NETWORKS if net.version == ip.version):
        raise AdbError("That address isn't on your local network.")
    if not 1 <= port <= 65535:
        raise AdbError("The port (the number after the colon) must be 1 to 65535.")
    return host, port


def parse_mdns_services(output: str) -> list[WifiService]:
    """Phones offering wireless debugging, from `adb mdns services`.

    Anyone on the network can advertise these, so only the address is used, and only after the
    same checks as a typed address. (The service name includes the phone's serial number, so it
    is never shown or logged.)
    """
    found = []
    for line in output_lines(output):
        m = _SERVICE_RE.match(line.strip())
        if not m:
            continue
        try:
            host, port = parse_address(m.group(3))
        except AdbError:
            continue
        kind = "pairing" if "pairing" in m.group(2) else "connect"
        service = WifiService(kind, host, port)
        if service not in found:
            found.append(service)
    return found


def wifi_services() -> list[WifiService]:
    return parse_mdns_services(_run(["mdns", "services"], timeout=15))


def pair(address: str, code: str) -> None:
    """Pair this PC with a phone whose "Pair device with pairing code" screen is open."""
    host, port = parse_address(address)
    code = code.strip().replace(" ", "")
    if not re.fullmatch(r"\d{6}", code):
        raise AdbError("The pairing code is the 6 digits shown on the phone.")
    try:
        # Without a code on the command line, `adb pair` asks for it and reads one line from
        # standard input; this keeps the code out of the process list other programs can read.
        out = _run(["pair", format_address(host, port)], timeout=30, input=code + "\n")
    except AdbError as exc:
        # adb on Windows can print "protocol fault" after pairing worked; the caller checks by
        # connecting, so only report errors that clearly mean the pairing failed.
        if "protocol fault" in str(exc).lower():
            return
        raise AdbError(_pair_error(str(exc))) from None
    if "successfully paired" not in out.lower() and "protocol fault" not in out.lower():
        raise AdbError(_pair_error(out))


def _pair_error(text: str) -> str:
    low = text.lower()
    if "wrong password" in low or "authentication" in low:
        return "The phone rejected the pairing code. Check it and try again."
    if "refused" in low or "unreachable" in low or "timed out" in low or "no route" in low:
        return (
            "Couldn't reach the phone. Make sure the pairing screen is still open and both "
            "are on the same Wi-Fi."
        )
    return "Pairing didn't work. Open a new pairing code on the phone and try again."


def connect(address: str) -> str:
    """Connect to a paired phone. Returns the adb serial of the connection."""
    host, port = parse_address(address)
    target = format_address(host, port)
    out = _run(["connect", target], timeout=30).strip().lower()
    if not (out.startswith("connected to") or out.startswith("already connected")):
        raise AdbError(
            "Couldn't connect. Check that Wireless debugging is on and this PC is paired "
            "(the address is on the Wireless debugging screen, not the pairing pop-up)."
        )
    return target


def disconnect(serial: str) -> None:
    if not is_wireless_serial(serial):
        raise AdbError("Only Wi-Fi connections can be disconnected here.")
    _run(["disconnect", serial], timeout=15)


# `find` tests that leave out any path with a line break ("\\n" or "\\r") in it. File listings
# are read line by line, so a file named "a.mp3<newline>b" would otherwise read as a different
# file "a.mp3". (Each pattern is built by the phone's shell: "*", the character, "*".) Any other
# control character or line separator is caught by parse_stat_listing.
FIND_NO_NEWLINES = "! -path \"$(printf '*\\n*')\" ! -path \"$(printf '*\\r*')\""


_SIZE_RE = re.compile("[0-9]+")
_MTIME_RE = re.compile("-?[0-9]+")


def parse_stat_listing(output: str) -> list[RemoteFile]:
    """Parse lines of `stat -c '%s|%Y|%n'` output, skipping hidden files and any path with a
    control character or line separator in it (it can't be told apart from a listing line)."""
    files = []
    for line in output_lines(output):
        parts = line.split("|", 2)
        if len(parts) != 3 or not (_SIZE_RE.fullmatch(parts[0]) and _MTIME_RE.fullmatch(parts[1])):
            continue
        if has_line_controls(parts[2]):
            continue
        if PurePosixPath(parts[2]).name.startswith("."):  # hidden, incl. unfinished uploads
            continue
        files.append(RemoteFile(path=parts[2], size=int(parts[0]), mtime=int(parts[1])))
    return sorted(files, key=lambda f: f.name.lower())


class AdbDevice:
    """Commands targeted at one device serial."""

    def __init__(self, serial: str, phone_id: str | None = None):
        self.serial = serial
        # The phone itself (see Device.key): use this, not `serial`, to recognize the same phone.
        self.phone_id = phone_id or serial

    def _adb(self, *args: str, timeout: float = 60) -> str:
        return _run(["-s", self.serial, *args], timeout=timeout)

    def shell(self, command: str, timeout: float = 60) -> str:
        return self._adb("shell", command, timeout=timeout)

    def getprop(self, key: str) -> str:
        return self.shell(f"getprop {shlex.quote(key)}").strip()

    def friendly_name(self) -> str:
        """The name the user gave the phone (Settings > About phone), else its marketing name."""
        for cmd in ("settings get global device_name", "getprop ro.product.marketname"):
            value = self.shell(cmd).strip()
            if value and value != "null":
                return value[:64]
        return ""

    def list_dir(self, remote_dir: str) -> list[RemoteFile]:
        """Files in the sound folder *remote_dir* and its subfolders (up to
        MAX_SUBFOLDER_DEPTH deep). Hidden files and anything in a hidden folder are skipped.
        Sorted with the top-level files first, then each subfolder in name order."""
        prefix = remote_dir.rstrip("/") + "/"
        files = [
            f
            for f in self._find_files(remote_dir, MAX_SUBFOLDER_DEPTH + 1)
            if f.path.startswith(prefix) and is_in_sound_folder(f.path)
        ]
        return sorted(files, key=lambda f: (f.subfolder.lower(), f.name.lower()))

    def list_all(self, remote_dir: str) -> list[RemoteFile]:
        """Every visible file under the sound folder *remote_dir*, however deep (up to 32
        levels) and whatever its folders are called. Lets a backup report the files list_dir
        leaves out; these paths are not validated, so never act on them, only show them."""
        prefix = remote_dir.rstrip("/") + "/"
        return [
            f
            for f in self._find_files(remote_dir, 32)
            if f.path.startswith(prefix)
            and not any(p.startswith(".") for p in f.path[len(prefix) :].split("/"))
        ]

    def _find_files(self, remote_dir: str, depth: int) -> list[RemoteFile]:
        d = shlex.quote(remote_dir)
        out = self.shell(
            f"[ -d {d} ] && find {d} -maxdepth {int(depth)} -type f {FIND_NO_NEWLINES} "
            f"-exec stat -c '%s|%Y|%n' {{}} + ; true"
        )
        return parse_stat_listing(out)

    def remote_size(self, remote: str) -> int | None:
        out = self.shell(f"stat -c %s {shlex.quote(remote)} 2>/dev/null; true").strip()
        return int(out) if out.isdigit() else None

    def push(
        self, local: Path, remote_dir: str, name: str | None = None, replace: bool = True
    ) -> str:
        """Upload *local* into *remote_dir* (as *name*, default its own name). Returns the path.

        With replace=True a file of the same name is replaced. With replace=False nothing is
        ever replaced: if the name is taken (as the phone itself compares names, so whatever
        its case or Unicode spelling) the upload is saved as `name (2).ext` and so on.

        The file is copied to a hidden temporary name, its size is checked, and only then is it
        renamed over the final name (a rename is atomic). If the phone disconnects midway, any
        existing file is untouched and the leftover temp file is removed on the next connect.
        """
        name = local.name if name is None else name
        if not valid_phone_file_name(name):
            raise AdbError(f"Not a usable file name: {name!r}")
        remote = str(PurePosixPath(remote_dir) / name)
        if not is_in_sound_folder(remote):
            raise AdbError(f"Refusing to upload outside the sound folders: {remote}")
        size = local.stat().st_size
        temp = str(PurePosixPath(remote_dir) / f".{secrets.token_hex(6)}{PARTIAL_SUFFIX}")
        self.shell(f"mkdir -p {shlex.quote(remote_dir)}")
        try:
            self._adb("push", str(local), temp, timeout=600)
            if self.remote_size(temp) != size:
                raise AdbError(f"Upload of {name} was incomplete; nothing was changed.")
            remote = self._move_into_place(temp, remote, replace)
        except AdbError:
            with contextlib.suppress(AdbError):  # best effort: the phone may already be gone
                self.shell(f"rm -f {shlex.quote(temp)}", timeout=10)
            raise
        # Android catalogued the file under its temp name; rescan so pickers show the real title.
        # If this fails (disconnect), phone_sounds.repair_titles() fixes it on the next connect.
        with contextlib.suppress(AdbError):
            self.rescan(remote)
        return remote

    _TAKEN = "ASM-NAME-TAKEN"

    def _move_into_place(self, temp: str, remote: str, replace: bool) -> str:
        """Rename the uploaded *temp* file to *remote* (see push). The phone checks whether the
        name is taken in the same command as the rename, so its own name matching decides.
        A folder of that name is never replaced (`mv` would move the file into it)."""
        directory, name = posixpath.split(remote)
        stem, dot, ext = name.rpartition(".")
        if not dot:
            stem, ext = name, ""
        candidate = name
        for n in range(2, 102):
            target = f"{directory}/{candidate}"
            if not (valid_phone_file_name(candidate) and is_in_sound_folder(target)):
                break
            t, q = shlex.quote(temp), shlex.quote(target)
            taken = f"[ -d {q} ]" if replace else f"[ -e {q} ] || [ -L {q} ]"
            out = self.shell(f"if {taken}; then echo {self._TAKEN}; else mv -f {t} {q}; fi")
            if self._TAKEN not in out:
                return target
            if replace:
                raise AdbError(f"There's a folder called {candidate} there; nothing was changed.")
            candidate = f"{stem} ({n}){dot}{ext}"
        raise AdbError(f"Couldn't find a free name for {name} on the phone; nothing was changed.")

    def rescan(self, remote: str) -> None:
        """Ask Android's media scanner to re-read *remote* (updates its title in sound pickers)."""
        uri = "file://" + quote(to_storage_path(remote), safe="/")
        self.shell(
            f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {shlex.quote(uri)}",
            timeout=20,
        )

    def pull(self, remote: str, local_dir: Path) -> Path:
        """Download *remote* into *local_dir*, never overwriting or leaving a partial file."""
        local_dir.mkdir(parents=True, exist_ok=True)
        dest = unique_path(local_dir / safe_local_name(PurePosixPath(remote).name))
        part = dest.with_name(dest.name + ".part")
        try:
            self._adb("pull", remote, str(part), timeout=600)
            os.replace(part, dest)
        finally:
            part.unlink(missing_ok=True)
        return dest

    def cleanup_partial_uploads(self) -> None:
        """Remove temp files left behind by uploads that a disconnect interrupted."""
        pattern = shlex.quote(".*" + PARTIAL_SUFFIX)
        depth = MAX_SUBFOLDER_DEPTH + 1
        for folder in SOUND_FOLDERS.values():
            d = shlex.quote(folder)
            self.shell(
                f"[ -d {d} ] && find {d} -maxdepth {depth} -type f -name {pattern} -delete; true"
            )

    def delete(self, remote: str) -> None:
        """Delete a sound. A subfolder left empty by this is removed too (never a sound folder
        itself, and `rmdir` only ever removes empty folders)."""
        parts = split_sound_path(remote)
        if parts is None:
            raise AdbError(f"Refusing to delete outside the sound folders: {remote}")
        self.shell(f"rm -f {shlex.quote(remote)}")
        root, subfolder, _name = parts
        levels = subfolder.split("/") if subfolder else []
        empty = [
            f"rmdir {shlex.quote(root + '/' + '/'.join(levels[:i]))} 2>/dev/null"
            for i in range(len(levels), 0, -1)  # deepest first
        ]
        if empty:
            with contextlib.suppress(AdbError):  # tidying only; the sound is already gone
                self.shell("; ".join(empty) + "; true", timeout=10)

    def install(self, apk: Path) -> None:
        """Install or update an app (`adb install -r`). Never grants permissions or downgrades."""
        out = self._adb("install", "-r", str(apk), timeout=600)
        if "Success" not in out:
            raise AdbError(out.strip() or "The phone did not install the app.")

    def uninstall(self, package: str) -> None:
        if not _PACKAGE_RE.match(package):
            raise AdbError(f"Not a package name: {package!r}")
        self._adb("uninstall", package, timeout=120)
