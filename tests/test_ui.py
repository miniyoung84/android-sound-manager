"""Headless UI tests. ADB is replaced with fakes; no phone is touched."""

import os
import threading
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from soundmanager import (  # noqa: E402
    adb,
    backup,
    companion,
    phone_apps,
    phone_contacts,
    phone_sounds,
    procs,
    sound_links,
)
from soundmanager.journal import Journal  # noqa: E402
from soundmanager.ui import contacts_panel as cp  # noqa: E402
from soundmanager.ui import main_window as mw  # noqa: E402
from soundmanager.ui.tasks import TaskRunner  # noqa: E402

# The real functions, kept before the window fixture replaces them, for tests that need them.
REAL_RECOVER_PENDING = phone_sounds.recover_pending
REAL_SET_DEFAULT = phone_sounds.set_default


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_until(predicate, timeout_ms=15000):
    """Process Qt events until *predicate* is true (returns early); generous for slow CI."""
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    timer.start(10)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    timer.stop()
    return predicate()


# --------------------------------------------------------------------------- TaskRunner


def test_runner_delivers_results_on_ui_thread(app):
    errors, results = [], []
    runner = TaskRunner(errors.append)
    ui_thread = threading.current_thread()

    runner.submit(lambda: threading.current_thread(), lambda t: results.append(t))
    runner.submit(lambda: 1 / 0)

    assert wait_until(lambda: results and errors)
    assert results[0] is not ui_thread  # work ran in the background...
    assert isinstance(errors[0], ZeroDivisionError)  # ...errors came back to the default handler
    assert not runner.busy
    runner.shutdown()


# --------------------------------------------------------------------------- main window

FILE = adb.RemoteFile("/sdcard/Ringtones/tone.mp3", 1000, 1_700_000_000)
CONTACTS = [
    phone_contacts.Contact(1, "Avery Example", True, None),
    phone_contacts.Contact(2, "Blake Sample", True, "content://media/external/audio/media/1"),
    phone_contacts.Contact(3, "Front Desk Org", False, None),
]


@pytest.fixture
def window(app, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(adb, "list_devices", lambda: [adb.Device("FAKE1", "device", "SM_X1")])
    monkeypatch.setattr(adb.AdbDevice, "friendly_name", lambda self: "Test Phone")
    monkeypatch.setattr(
        adb.AdbDevice,
        "list_dir",
        lambda self, d: [FILE] if d.endswith("Ringtones") else [],
    )
    monkeypatch.setattr(
        phone_sounds,
        "available_keys",
        lambda dev, s: ["ringtone", "ringtone_2"] if s == "ringtone" else [s],
    )
    monkeypatch.setattr(
        phone_sounds,
        "get_default",
        lambda dev, k: phone_sounds.DefaultSound(k, "content://x", "Old", None),
    )

    def fake_set(dev, key, path, journal=None):
        calls.append((key, path))
        return {key: "content://x"}

    monkeypatch.setattr(phone_sounds, "set_default", fake_set)
    monkeypatch.setattr(phone_sounds, "recover_pending", lambda dev, journal: None)
    monkeypatch.setattr(  # nothing uses the phone's files (see test_sound_links.py)
        sound_links,
        "find_links",
        lambda dev, paths: {p: sound_links.SoundLinks(p, 1) for p in paths},
    )
    monkeypatch.setattr(phone_sounds, "repair_titles", lambda dev: 0)
    monkeypatch.setattr(adb.AdbDevice, "cleanup_partial_uploads", lambda self: None)
    monkeypatch.setattr(phone_contacts, "list_contacts", lambda dev: list(CONTACTS))
    monkeypatch.setattr(
        phone_contacts, "describe_ringtones", lambda dev, uris: {u: "tone.mp3" for u in uris}
    )
    contact_calls = []
    monkeypatch.setattr(
        phone_contacts,
        "set_contact_ringtone",
        lambda dev, cid, path: contact_calls.append((cid, path)) or None,
    )
    monkeypatch.setattr(companion, "installed_version", lambda dev: companion.Version(2, "0.2.0"))
    monkeypatch.setattr(companion, "source_version", lambda *a: companion.Version(3, "0.3.0"))
    monkeypatch.setattr(companion, "available", lambda *a: True)
    w = mw.MainWindow(journal=Journal(tmp_path / "journal"), library_dir=tmp_path / "lib")
    w.calls, w.contact_calls = calls, contact_calls
    assert wait_until(
        lambda: (
            w.panels[0].table.rowCount() == 1
            and w.contacts_panel.table.rowCount() == len(CONTACTS)
            and not w.runner.busy
        )
    )
    yield w
    w.close()


def test_window_lists_phone_and_files(window):
    assert window.device_combo.currentText() == "Test Phone (SM-X1)"
    panel = window.panels[0]
    assert panel.table.item(0, 0).text() == "tone.mp3"
    assert "SIM 1" in panel.current_label.text() and "SIM 2" in panel.current_label.text()


def test_unplug_and_replug_updates_window(window):
    panel = window.panels[0]
    window._on_devices([])  # unplugged
    assert window.device() is None
    assert panel.table.rowCount() == 0 and not panel.set_button.isEnabled()
    assert "No phone found" in window.device_combo.currentText()

    window._on_devices([adb.Device("FAKE1", "unauthorized")])  # replugged, not yet allowed
    assert window.device() is None
    assert "Allow" in window.statusBar().currentMessage()

    window._on_devices([adb.Device("FAKE1", "device", "SM_X1")])  # allowed
    assert wait_until(lambda: panel.table.rowCount() == 1 and not window.runner.busy)
    assert window.device_combo.currentText() == "Test Phone (SM-X1)"


def test_set_menu_requires_selection_and_confirmation(window, monkeypatch):
    panel = window.panels[0]

    panel._build_set_menu()  # nothing selected: only a disabled hint
    actions = panel.set_menu.actions()
    assert len(actions) == 1 and not actions[0].isEnabled()

    panel.table.selectRow(0)
    panel._build_set_menu()
    labels = [a.text() for a in panel.set_menu.actions() if not a.isSeparator()]
    assert labels == ["SIM 1…", "SIM 2…", "All SIMs…"]

    # Declining the confirmation must not change anything.
    monkeypatch.setattr(mw, "_message", lambda *a, **k: False)
    panel.set_menu.actions()[0].trigger()
    QCoreApplication.processEvents()
    assert window.calls == []

    # Confirming applies it and enables Undo.
    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    panel.set_menu.actions()[0].trigger()
    assert wait_until(lambda: window.calls and not window.runner.busy)
    assert window.calls == [("ringtone", FILE.path)]
    assert wait_until(lambda: panel.undo_button.isEnabled())


def test_upload_rejects_non_audio_and_confirms_overwrite(window, monkeypatch, tmp_path):
    panel = window.panels[0]
    pushed, prompts = [], []
    monkeypatch.setattr(adb.AdbDevice, "push", lambda self, p, d: pushed.append(p.name))
    monkeypatch.setattr(mw, "_message", lambda _p, title, *a, **k: prompts.append(title) or False)

    doc = tmp_path / "notes.txt"
    doc.write_text("x")
    clash = tmp_path / "TONE.mp3"  # same name, different case: still a clash on the phone
    clash.write_bytes(b"x")

    panel.upload_paths([str(doc), str(clash)])
    assert wait_until(lambda: len(prompts) == 2 and not window.runner.busy)
    assert prompts == ["Not audio", "Replace files?"]
    assert pushed == []  # user declined the overwrite


# --------------------------------------------------------------------------- contacts tab


def visible_names(panel):
    return [
        panel.table.item(r, 0).text()
        for r in range(panel.table.rowCount())
        if not panel.table.isRowHidden(r)
    ]


def test_contacts_tab_filters(window):
    panel = window.contacts_panel
    assert visible_names(panel) == ["Avery Example", "Blake Sample"]  # hides no-number contact
    panel.only_custom.setChecked(True)
    assert visible_names(panel) == ["Blake Sample"]
    panel.only_custom.setChecked(False)
    panel.search.setText("aver")
    assert visible_names(panel) == ["Avery Example"]
    assert panel.table.item(1, 1).text() == "♪ tone.mp3"


def test_contact_change_needs_confirmation(window, monkeypatch):
    panel = window.contacts_panel
    panel.table.selectRow(0)
    panel.sound_combo.setCurrentIndex(panel.sound_combo.findText("tone.mp3"))

    monkeypatch.setattr(cp, "message", lambda *a, **k: False)
    panel.apply()
    QCoreApplication.processEvents()
    assert window.contact_calls == []

    monkeypatch.setattr(cp, "message", lambda *a, **k: True)
    panel.apply()
    assert wait_until(lambda: window.contact_calls and not window.runner.busy)
    assert window.contact_calls == [(1, FILE.path)]
    assert wait_until(lambda: panel.undo_button.isEnabled())


def test_disconnect_errors_dont_pop_dialogs(window, monkeypatch):
    dialogs = []
    monkeypatch.setattr(mw, "_message", lambda *a, **k: dialogs.append(a) or False)
    for _ in range(3):  # several queued tasks failing at once
        window.show_error(adb.AdbError("adb: device 'FAKE1' not found"))
    assert dialogs == []
    assert "disconnected" in window.statusBar().currentMessage().lower()
    window.show_error(adb.AdbError("Refusing to upload outside the sound folders"))
    assert len(dialogs) == 1  # real errors still get a dialog


# --------------------------------------------------------------------------- library tab


def test_library_lists_and_sends_to_phone(window, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    lib.mkdir(exist_ok=True)
    (lib / "chime.mp3").write_bytes(b"x")
    panel = window.library_panel
    panel.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 1 and not window.media_runner.busy)
    assert panel.table.item(0, 0).text() == "chime.mp3"

    panel._build_send_menu()  # nothing selected yet
    assert not panel.send_menu.actions()[0].isEnabled()

    panel.table.selectRow(0)
    panel._build_send_menu()
    assert [a.text() for a in panel.send_menu.actions()] == [
        "To Ringtones",
        "To Notifications",
        "To Alarms",
        "",
        "Send and set as",
    ]
    sent = []
    target = window.folder_panel("Notifications")
    monkeypatch.setattr(target, "upload_paths", lambda paths: sent.extend(paths))
    panel.send_menu.actions()[1].trigger()
    assert sent == [str(lib / "chime.mp3")]


def menu_entries(menu):
    """Flatten a menu into (path, action) pairs, e.g. ("As ringtone/SIM 1…", action)."""
    out = []
    for a in menu.actions():
        if a.isSeparator():
            continue
        if a.menu():
            out += [(f"{a.text()}/{p}", sub) for p, sub in menu_entries(a.menu())]
        else:
            out.append((a.text(), a))
    return out


def test_send_and_set_uploads_then_sets_after_confirming(window, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    lib.mkdir(exist_ok=True)
    (lib / "tone.mp3").write_bytes(b"x")  # same name as the phone's file: must not replace it
    panel = window.library_panel
    panel.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 1 and not window.media_runner.busy)
    panel.table.selectRow(0)
    panel._build_send_menu()
    entries = dict(menu_entries(panel.send_menu.actions()[-1].menu()))
    assert list(entries) == [
        "As ringtone/SIM 1…",
        "As ringtone/SIM 2…",
        "As ringtone/All SIMs…",
        "As notification sound…",
        "As alarm…",
    ]
    pushed = []
    monkeypatch.setattr(
        adb.AdbDevice,
        "push",
        lambda self, p, d, name=None, replace=True: (
            pushed.append((p.name, d, name, replace)) or f"{d}/{name}"
        ),
    )

    questions = []
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: questions.append(text) or False)
    entries["As ringtone/SIM 2…"].trigger()
    QCoreApplication.processEvents()
    assert pushed == [] and window.calls == []  # declined: nothing happens
    assert "SIM 2:  Old  →  tone.mp3" in questions[0]

    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    entries["As ringtone/SIM 2…"].trigger()
    assert wait_until(lambda: window.calls and not window.runner.busy)
    assert pushed == [("tone.mp3", "/sdcard/Ringtones", "tone (2).mp3", False)]  # never replaces
    assert window.calls == [("ringtone_2", "/sdcard/Ringtones/tone (2).mp3")]
    assert wait_until(lambda: window.panels[0].undo_button.isEnabled())


def test_editor_save_and_set(window, tmp_path, monkeypatch):
    from soundmanager import audio
    from soundmanager.ui import editor_dialog as ed

    monkeypatch.setattr(audio, "waveform_peaks", lambda src: ([0.5] * 10, 4.0))
    monkeypatch.setattr(
        audio, "export", lambda src, out, spec: (out.write_bytes(b"rendered"), out)[1]
    )
    src = tmp_path / "source.mp3"
    src.write_bytes(b"x")
    lib = tmp_path / "lib"
    dialog = ed.EditorDialog(window, src, lib)
    assert wait_until(lambda: dialog.save_button.isEnabled())
    dialog._build_save_set_menu()
    entries = dict(menu_entries(dialog.save_set_menu))
    sent = []
    alarms = window.folder_panel("Alarms")
    monkeypatch.setattr(
        alarms, "send_and_set", lambda path, keys, serial: sent.append((path, keys, serial))
    )

    monkeypatch.setattr(mw, "_message", lambda *a, **k: False)
    entries["As alarm…"].trigger()
    QCoreApplication.processEvents()
    assert dialog.saved_path is None and sent == []  # declined: not even saved

    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    entries["As alarm…"].trigger()
    assert wait_until(lambda: sent and not window.media_runner.busy)
    # "alarm" is the fixture's key for alarms; FAKE1 is the phone the user confirmed for.
    assert sent == [(lib / "source (edit).mp3", ["alarm"], "FAKE1")]
    assert sent[0][0].read_bytes() == b"rendered"


def test_send_and_set_does_nothing_if_the_phone_changed(window, tmp_path, monkeypatch):
    shown, pushed = [], []
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: shown.append(text))
    monkeypatch.setattr(adb.AdbDevice, "push", lambda *a, **k: pushed.append(a))
    window.folder_panel("Alarms").send_and_set(tmp_path / "x.mp3", ["alarm"], "OTHER-PHONE")
    QCoreApplication.processEvents()
    assert pushed == [] and window.calls == []
    assert "isn't connected" in shown[0]


def test_editor_save_and_set_needs_phone(window, tmp_path, monkeypatch):
    from soundmanager import audio
    from soundmanager.ui import editor_dialog as ed

    monkeypatch.setattr(audio, "waveform_peaks", lambda src: ([0.5] * 10, 4.0))
    src = tmp_path / "source.mp3"
    src.write_bytes(b"x")
    window._on_devices([])
    dialog = ed.EditorDialog(window, src, tmp_path / "lib")
    dialog._build_save_set_menu()
    actions = dialog.save_set_menu.actions()
    assert len(actions) == 1 and not actions[0].isEnabled()
    dialog.reject()


def test_library_send_needs_phone(window):
    window._on_devices([])
    window.library_panel._build_send_menu()
    actions = window.library_panel.send_menu.actions()
    assert len(actions) == 1 and "Connect your phone" in actions[0].text()


def test_library_rejects_bad_links_without_downloading(window, monkeypatch):
    shown = []
    monkeypatch.setattr(
        "soundmanager.ui.library_panel.message", lambda _p, _t, text, **k: shown.append(text)
    )
    monkeypatch.setattr(
        "soundmanager.youtube.download_audio",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not download")),
    )
    window.library_panel.url.setText("file:///C:/Windows/win.ini")
    window.library_panel.download()
    assert shown and "http" in shown[0]


def test_no_phone_at_startup_says_so(app, monkeypatch, tmp_path):
    monkeypatch.setattr(adb, "list_devices", lambda: [])
    w = mw.MainWindow(journal=Journal(tmp_path / "j"), library_dir=tmp_path / "lib")
    assert wait_until(lambda: "No phone found" in w.device_combo.currentText())
    w.close()


def test_message_sound_dialog_guides_and_opens_settings(window, monkeypatch):
    from soundmanager import phone_settings

    opened = []
    monkeypatch.setattr(phone_settings, "open_conversation_settings", lambda dev: opened.append(1))
    dlg = cp.MessageSoundDialog(window, "Avery Example", ["Ding Dong.ogg", "chirp.mp3"])
    steps = dlg.steps.text()
    assert "Avery Example" in steps and "“Ding Dong”" in steps
    dlg.sound_combo.setCurrentIndex(1)
    assert "“chirp”" in dlg.steps.text()
    dlg.open_conversations()
    assert wait_until(lambda: opened and not window.runner.busy)
    dlg.accept()


# --------------------------------------------------------------------------- app sounds

APPS = [
    phone_apps.App(
        "com.example.chat",
        channels=[
            phone_apps.Channel("dm", "Direct messages", 4, phone_apps.DEFAULT_NOTIFICATION_URI),
            phone_apps.Channel("promo", "Promotions", 2, phone_apps.DEFAULT_NOTIFICATION_URI),
        ],
    ),
    phone_apps.App(
        "com.example.news", blocked=True, channels=[phone_apps.Channel("a", "All", 3, None)]
    ),
]


def test_app_sounds_loads_filters_and_opens(window, monkeypatch):
    panel = window.app_sounds_panel
    assert panel.tree.topLevelItemCount() == 0  # not loaded until the tab is shown
    opened = []
    monkeypatch.setattr(phone_apps, "list_apps", lambda dev, launcher_only=True: list(APPS))
    monkeypatch.setattr(
        phone_apps,
        "describe_sounds",
        lambda dev, apps: {phone_apps.DEFAULT_NOTIFICATION_URI: "Default"},
    )
    monkeypatch.setattr(
        phone_apps, "open_channel_settings", lambda dev, pkg, cid: opened.append((pkg, cid))
    )
    panel.reload()
    assert wait_until(lambda: panel.tree.topLevelItemCount() == 2 and not window.runner.busy)
    chat = panel.tree.topLevelItem(0)
    assert chat.text(0) == "Example" and chat.child(0).text(1) == "Default"
    assert "Silent category" in chat.child(1).text(2)
    assert panel.tree.topLevelItem(1).child(0).text(2) == "Notifications off"

    panel.only_sound.setChecked(True)  # hides the silent category and the blocked app
    assert chat.child(1).isHidden() and panel.tree.topLevelItem(1).isHidden()
    panel.search.setText("direct")
    assert not chat.isHidden() and not chat.child(0).isHidden()

    assert not panel.open_button.isEnabled()
    panel.tree.setCurrentItem(chat.child(0))
    assert panel.open_button.isEnabled()
    panel.open_selected()
    assert wait_until(lambda: opened and not window.runner.busy)
    assert opened == [("com.example.chat", "dm")]


# --------------------------------------------------------------------------- phone app, backup


def test_phone_app_button_offers_update_and_confirms(window, monkeypatch):
    assert wait_until(lambda: window.app_button.text().startswith("Update"))
    assert window.app_button.text() == "Update phone app (0.2.0 → 0.3.0)"
    installs = []
    monkeypatch.setattr(companion, "needs_build", lambda *a, **k: False)
    monkeypatch.setattr(companion, "install", lambda dev, apk: installs.append(apk))

    questions = []
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: questions.append(text) or False)
    window.install_phone_app()
    QCoreApplication.processEvents()
    assert installs == [] and "from 0.2.0 to 0.3.0" in questions[0]

    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    monkeypatch.setattr(companion, "installed_version", lambda dev: companion.Version(3, "0.3.0"))
    window.install_phone_app()
    assert wait_until(lambda: installs and not window.media_runner.busy and not window.runner.busy)
    assert wait_until(lambda: window.app_button.text() == "Phone app 0.3.0 ✓")


def test_phone_app_signature_mismatch_asks_before_uninstalling(window, monkeypatch):
    monkeypatch.setattr(companion, "needs_build", lambda *a, **k: False)

    def refuse(dev, apk):
        raise companion.SignatureMismatch("signed on a different computer")

    monkeypatch.setattr(companion, "install", refuse)
    reinstalled = []
    monkeypatch.setattr(companion, "reinstall", lambda dev, apk: reinstalled.append(apk))
    answers = iter([True, False])  # yes to updating, no to uninstalling
    monkeypatch.setattr(mw, "_message", lambda *a, **k: next(answers))
    window.install_phone_app()
    assert wait_until(lambda: not window.media_runner.busy and not window._app_busy)
    QCoreApplication.processEvents()
    assert reinstalled == []


def test_backup_and_restore_buttons(window, monkeypatch, tmp_path):
    dest = tmp_path / "phone"
    monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", lambda *a, **k: (str(dest), ""))
    made = []
    monkeypatch.setattr(
        backup,
        "create_backup",
        lambda dev, path: made.append(path) or backup.BackupSummary(files=2, bytes=2048),
    )
    shown = []
    monkeypatch.setattr(mw, "_message", lambda _p, title, text, **k: shown.append(title) or False)
    window.backup_phone()
    assert wait_until(lambda: shown and not window.runner.busy)
    assert made == [tmp_path / "phone.zip"] and shown == ["Backup saved"]

    # Restore: nothing changes unless the plan is confirmed.
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", lambda *a, **k: (str(made[0]), ""))
    zip_path = made[0]
    import zipfile

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            "manifest.json",
            '{"format": "sound-manager-backup", "version": 1, "files": '
            '[{"folder": "Alarms", "file": "wake.mp3", "size": 1}], "defaults": {}, '
            '"contacts": []}',
        )
        zf.writestr("Alarms/wake.mp3", b"x")
    restored = []

    def fake_restore(dev, source, plan, journal, undo):
        restored.append(source)
        undo.settings["ringtone"] = "content://old"  # what a real restore records
        return undo

    monkeypatch.setattr(backup, "restore", fake_restore)
    # The planner itself is tested in test_backup.py against a fake phone.
    monkeypatch.setattr(
        backup,
        "plan_restore",
        lambda dev, manifest: backup.RestorePlan(
            manifest, [(manifest.files[0][0], 1, "wake.mp3")], 0, {}, [], [], [], 0
        ),
    )
    shown.clear()
    window.restore_phone()
    assert wait_until(lambda: shown and not window.runner.busy)
    assert shown == ["Restore"] and restored == []  # declined

    assert window.undo_restore_button.isHidden()
    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    window.restore_phone()
    assert wait_until(lambda: restored and not window.runner.busy)
    assert not window.undo_restore_button.isHidden()
    assert window.undo_restore_button.isEnabled()

    undone = []
    monkeypatch.setattr(backup, "undo_restore", lambda dev, undo, journal: undone.append(undo))
    window.undo_restore()
    assert wait_until(lambda: undone and not window.runner.busy)
    assert undone[0].settings == {"ringtone": "content://old"}
    assert window.undo_restore_button.isHidden()


# --------------------------------------------------------------------------- Wi-Fi


def test_switching_from_usb_to_wifi_keeps_the_same_phone(window):
    window.folder_panel("Ringtones").undo_phone = "FAKE1"
    window._on_devices([adb.Device("192.168.1.20:41234", "device", "SM_X1", phone_id="FAKE1")])
    dev = window.device()
    assert dev.serial == "192.168.1.20:41234" and dev.phone_id == "FAKE1"
    assert window.device_combo.currentText().endswith("· Wi-Fi")
    # Undo and crash recovery follow the phone, not the connection.
    assert dev.phone_id == window.folder_panel("Ringtones").undo_phone


def test_wifi_dialog_pairs_and_reports_back(window, monkeypatch):
    from soundmanager import wifi
    from soundmanager.ui import wifi_dialog as wd

    phone = wifi.WifiPhone("192.168.1.20", 37001, 41234)
    monkeypatch.setattr(wifi, "find_phones", lambda: [phone])
    calls, connected = [], []
    monkeypatch.setattr(wifi, "connect_phone", lambda *a: calls.append(a) or "192.168.1.20:41234")
    dialog = wd.WifiDialog(window, connected.append)
    assert wait_until(lambda: dialog.phone_combo.count() == 2 and not dialog.runner.busy)
    assert dialog.phone_combo.currentText() == "Phone at 192.168.1.20 (ready to pair)"
    assert not dialog.address_edit.isVisible()

    from PySide6.QtTest import QTest

    QTest.keyClicks(dialog.code_edit, "12ab34")  # the field only takes digits
    assert dialog.code_edit.text() == "1234"
    dialog.connect_phone()  # too short: refused without calling adb
    assert calls == [] and "6 digits" in dialog.status_label.text()

    dialog.code_edit.setText("123456")
    dialog.connect_phone()
    assert wait_until(lambda: connected)
    assert calls == [(phone, "", "123456")]
    assert connected == ["192.168.1.20:41234"]
    assert dialog.code_edit.text() == ""  # a pairing code is only good once


def test_wifi_dialog_shows_errors(window, monkeypatch):
    from soundmanager import wifi
    from soundmanager.ui import wifi_dialog as wd

    monkeypatch.setattr(wifi, "find_phones", lambda: [])

    def fail(*a):
        raise adb.AdbError("That address isn't on your local network.")

    monkeypatch.setattr(wifi, "connect_phone", fail)
    dialog = wd.WifiDialog(window, lambda s: None)
    assert wait_until(lambda: not dialog.runner.busy)
    assert "No phone found" in dialog.status_label.text()
    assert dialog.phone_combo.currentText() == wd.TYPE_ADDRESS
    dialog.address_edit.setText("8.8.8.8:5555")
    dialog.connect_phone()
    assert wait_until(lambda: "local network" in dialog.status_label.text())
    assert dialog.connect_button.isEnabled()
    dialog.reject()


# --------------------------------------------------------------------------- folders


def test_library_folders_filter_move_and_send_into_the_same_folder(window, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    (lib / "Cartoons").mkdir(parents=True)
    (lib / "top.mp3").write_bytes(b"x")
    (lib / "Cartoons" / "chime.mp3").write_bytes(b"x")
    panel = window.library_panel
    panel.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 2 and not window.media_runner.busy)
    assert [panel.table.item(r, 1).text() for r in range(2)] == ["", "Cartoons"]
    combo = panel.folder_filter
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "All folders",
        "Top level",
        "Cartoons",
    ]
    combo.setCurrentIndex(2)  # show just "Cartoons"
    assert panel.table.rowCount() == 1 and panel.table.item(0, 0).text() == "chime.mp3"

    # Sent to the phone, a sound goes into the folder of the same name there.
    pushed = []
    monkeypatch.setattr(adb.AdbDevice, "push", lambda self, p, d: pushed.append((p.name, d)))
    panel.table.selectRow(0)
    panel.send_to("Notifications")
    assert wait_until(lambda: pushed and not window.runner.busy)
    assert pushed == [("chime.mp3", "/sdcard/Notifications/Cartoons")]

    # New folder (inside the one shown), then move the sound to the top level.
    monkeypatch.setattr(
        "soundmanager.ui.library_panel.QInputDialog.getText", lambda *a, **k: ("Old", True)
    )
    panel.new_folder()
    assert wait_until(lambda: combo.currentData() == "Cartoons/Old" and not panel._busy)
    assert (lib / "Cartoons" / "Old").is_dir()
    combo.setCurrentIndex(combo.findData("Cartoons"))
    panel.table.selectRow(0)
    panel._build_move_menu()
    assert [a.text() for a in panel.move_menu.actions()] == [
        "Top level",
        "Cartoons",
        "Cartoons  ›  Old",
    ]
    panel.move_menu.actions()[0].trigger()
    assert wait_until(lambda: (lib / "chime.mp3").exists() and not panel._busy)
    assert not (lib / "Cartoons" / "chime.mp3").exists()


def test_library_new_folder_refuses_bad_names(window, monkeypatch):
    shown = []
    monkeypatch.setattr(
        "soundmanager.ui.library_panel.QInputDialog.getText", lambda *a, **k: ("../x", True)
    )
    monkeypatch.setattr(
        "soundmanager.ui.library_panel.message", lambda _p, _t, text, **k: shown.append(text)
    )
    window.library_panel.new_folder()
    assert shown and "can't be used" in shown[0]


def test_phone_folder_tab_shows_subfolders_and_uploads_into_the_one_shown(
    window, monkeypatch, tmp_path
):
    files = [
        adb.RemoteFile("/sdcard/Ringtones/tone.mp3", 1000, 1_700_000_000),
        adb.RemoteFile("/sdcard/Ringtones/Cartoons/theme.ogg", 2000, 1_700_000_000),
    ]
    monkeypatch.setattr(
        adb.AdbDevice, "list_dir", lambda self, d: files if d.endswith("Ringtones") else []
    )
    panel = window.panels[0]
    panel.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 2 and not window.runner.busy)
    assert panel.table.item(1, 1).text() == "Cartoons"
    panel.folder_filter.setCurrentIndex(panel.folder_filter.findData("Cartoons"))
    assert panel.table.rowCount() == 1 and panel.table.item(0, 0).text() == "theme.ogg"

    pushed, prompts = [], []
    monkeypatch.setattr(adb.AdbDevice, "push", lambda self, p, d: pushed.append((p.name, d)))
    monkeypatch.setattr(mw, "_message", lambda _p, title, *a, **k: prompts.append(title) or True)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "THEME.ogg").write_bytes(b"x")  # clashes with the file in "Cartoons" only
    (outside / "tone.mp3").write_bytes(b"x")  # same name as a top-level file: no clash here
    panel.upload_paths([str(outside / "THEME.ogg"), str(outside / "tone.mp3")])
    assert wait_until(lambda: len(pushed) == 2 and not window.runner.busy)
    assert prompts == ["Replace files?"]
    assert pushed == [
        ("THEME.ogg", "/sdcard/Ringtones/Cartoons"),
        ("tone.mp3", "/sdcard/Ringtones/Cartoons"),
    ]


def test_phone_folder_filter_offers_parent_folders_and_shows_what_is_inside(window, monkeypatch):
    files = [
        adb.RemoteFile("/sdcard/Ringtones/tone.mp3", 1000, 1_700_000_000),
        adb.RemoteFile("/sdcard/Ringtones/Games/Mario/Galaxy/star.ogg", 2000, 1_700_000_000),
        adb.RemoteFile("/sdcard/Ringtones/Games/Mario/coin.ogg", 2000, 1_700_000_000),
        adb.RemoteFile("/sdcard/Ringtones/Games Extra/beep.ogg", 2000, 1_700_000_000),
    ]
    monkeypatch.setattr(
        adb.AdbDevice, "list_dir", lambda self, d: files if d.endswith("Ringtones") else []
    )
    panel = window.panels[0]
    panel.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 4 and not window.runner.busy)
    combo = panel.folder_filter
    # "Games" only holds a folder, but it's still offered; a folder's subfolders sit under it.
    assert [combo.itemData(i) for i in range(combo.count())] == [
        None,
        "",
        "Games",
        "Games/Mario",
        "Games/Mario/Galaxy",
        "Games Extra",
    ]
    names = lambda: sorted(panel.table.item(r, 0).text() for r in range(panel.table.rowCount()))  # noqa: E731
    combo.setCurrentIndex(combo.findData("Games"))
    assert names() == ["coin.ogg", "star.ogg"]  # not "Games Extra"
    combo.setCurrentIndex(combo.findData("Games/Mario/Galaxy"))
    assert names() == ["star.ogg"]
    combo.setCurrentIndex(combo.findData(""))
    assert names() == ["tone.mp3"]


def test_wifi_reconnect_repairs_a_change_interrupted_earlier(window, monkeypatch):
    """The journal follows the phone (its own ID), not the Wi-Fi address it reconnects on."""
    from fakes import TONE, FakePhone

    phone = FakePhone(settings={"ringtone": "content://old"}, media=[TONE])
    phone.serial = "PHONE-ID-1"  # (the fake's phone_id is its serial)
    keys = ("ringtone", "ringtone_CONSTANT_PATH", "ringtone_set")
    before = {k: phone.settings.get(k) for k in keys}
    phone.disconnect_after_writes = 1  # half-applied when the connection dropped
    with pytest.raises(adb.AdbError):
        REAL_SET_DEFAULT(phone, "ringtone", "/sdcard/Ringtones/My Tone, v2.mp3", window.journal)
    assert window.journal.load("PHONE-ID-1") is not None
    phone.reconnect()

    monkeypatch.setattr(phone_sounds, "recover_pending", REAL_RECOVER_PENDING)
    monkeypatch.setattr(adb.AdbDevice, "shell", lambda self, cmd, timeout=60: phone.shell(cmd))
    wifi = adb.Device("192.168.1.20:41234", "device", "SM_X1", phone_id="PHONE-ID-1")
    assert wifi.serial != wifi.key
    window._on_devices([wifi])
    assert wait_until(lambda: window.journal.load("PHONE-ID-1") is None and not window.runner.busy)
    assert {k: phone.settings.get(k) for k in keys} == before


def test_repairs_made_during_a_task_are_shown(window, monkeypatch):
    shown = []
    monkeypatch.setattr(mw, "_message", lambda _p, title, text, **k: shown.append((title, text)))
    window.journal.add_note("A sound change interrupted by a disconnect was rolled back.")
    window.runner.submit(lambda: None)
    assert wait_until(lambda: shown)
    assert shown == [("Repaired", "A sound change interrupted by a disconnect was rolled back.")]


def test_backup_dialog_lists_sounds_it_couldnt_save(window, monkeypatch, tmp_path):
    monkeypatch.setattr(
        mw.QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "b.zip"), "")
    )
    summary = backup.BackupSummary(
        files=3,
        skipped_files=[
            ("Ringtones/odd.", "its name ends with a dot or space"),
            ("Alarms/A/B/C/D/x.ogg", "it's more than 3 folders deep"),
        ],
    )
    monkeypatch.setattr(backup, "create_backup", lambda dev, path: summary)
    shown = []
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: shown.append(text))
    window.backup_phone()
    assert wait_until(lambda: shown and not window.runner.busy)
    assert "Saved 3 sound(s)" in shown[0]
    assert "2 sound(s) couldn't be backed up:" in shown[0]
    assert "Alarms/A/B/C/D/x.ogg: it's more than 3 folders deep" in shown[0]


def test_backups_start_in_the_real_documents_folder():
    from PySide6.QtCore import QStandardPaths

    where = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    assert mw._documents_dir() == Path(where)


def test_delete_says_what_uses_the_sound(window, monkeypatch):
    links = sound_links.SoundLinks(FILE.path, 5, ("notification_sound",), (1, 2))
    monkeypatch.setattr(sound_links, "find_links", lambda dev, paths: {FILE.path: links})
    deleted, questions = [], []
    monkeypatch.setattr(adb.AdbDevice, "delete", lambda self, path: deleted.append(path))
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: questions.append(text) or False)
    panel = window.panels[0]
    panel.table.selectRow(0)
    panel.delete()
    assert wait_until(lambda: questions and not window.runner.busy)
    assert (
        "“tone.mp3” is the ringtone for 2 contacts and your default notification sound."
        in questions[0]
    )
    assert "go back to the phone's default" in questions[0]
    assert deleted == []  # declined

    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    panel.delete()
    assert wait_until(lambda: deleted and not window.runner.busy)
    assert deleted == [FILE.path]


def test_replacing_a_sound_moves_what_used_it(window, monkeypatch, tmp_path):
    links = sound_links.SoundLinks(FILE.path, 5, ("ringtone",), (1,))
    monkeypatch.setattr(sound_links, "find_links", lambda dev, paths: {FILE.path: links})
    relinked, shown = [], []

    def relink(dev, old, new_path, journal):
        relinked.append((old, new_path))
        return sound_links.Relinked(["your default ringtone"])

    monkeypatch.setattr(sound_links, "relink", relink)
    monkeypatch.setattr(adb.AdbDevice, "push", lambda self, p, d: f"{d}/{p.name}")
    monkeypatch.setattr(mw, "_message", lambda _p, title, *a, **k: shown.append(title) or True)
    local = tmp_path / "tone.mp3"
    local.write_bytes(b"x")
    panel = window.panels[0]
    panel.upload_paths([str(local)])
    assert wait_until(lambda: relinked and not window.runner.busy)
    assert shown == ["Replace files?"]
    assert relinked == [(links, "/sdcard/Ringtones/tone.mp3")]
    assert "Moved to the new version" in window.statusBar().currentMessage()

    # The phone drops while the links are being moved: the user hears which may be lost.
    def drop(dev, old, new_path, journal):
        exc = adb.AdbError("adb: device 'FAKE1' not found")
        exc.relinked = sound_links.Relinked([], old)
        raise exc

    monkeypatch.setattr(sound_links, "relink", drop)
    texts = []
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: texts.append(text) or True)
    panel.upload_paths([str(local)])
    assert wait_until(lambda: len(texts) == 2 and not window.runner.busy)
    assert "tone.mp3: the ringtone for 1 contact and your default ringtone" in texts[1]
    assert window.journal.take_saved_notes() == []  # shown, so not shown again next time


def test_links_being_moved_are_noted_for_the_next_start(window, monkeypatch, tmp_path):
    """If the app is closed or killed while a replaced sound's links are moved, the next start
    says what may not have been moved."""
    links = sound_links.SoundLinks(FILE.path, 5, ("ringtone",), (1,))
    monkeypatch.setattr(sound_links, "find_links", lambda dev, paths: {FILE.path: links})
    next_start = []

    def relink(dev, old, new_path, journal):
        # What a new start would show if the app ended right now.
        next_start.extend(Journal(journal.directory).take_saved_notes())
        return sound_links.Relinked(["your default ringtone"])

    monkeypatch.setattr(sound_links, "relink", relink)
    monkeypatch.setattr(adb.AdbDevice, "push", lambda self, p, d: f"{d}/{p.name}")
    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    local = tmp_path / "tone.mp3"
    local.write_bytes(b"x")
    window.panels[0].upload_paths([str(local)])
    assert wait_until(lambda: next_start and not window.runner.busy)
    assert "tone.mp3: the ringtone for 1 contact and your default ringtone" in next_start[0]
    assert window.journal.take_saved_notes() == []  # done: nothing left for the next start


def test_notes_left_by_the_last_run_are_shown_at_start(app, monkeypatch, tmp_path):
    monkeypatch.setattr(adb, "list_devices", lambda: [])
    journal = Journal(tmp_path / "j")
    journal.save_note("relink-1", "These may not have been moved: tone.mp3")
    shown = []
    monkeypatch.setattr(mw, "_message", lambda _p, title, text, **k: shown.append((title, text)))
    w = mw.MainWindow(journal=journal, library_dir=tmp_path / "lib")
    assert wait_until(lambda: shown)
    assert shown == [("Not finished last time", "These may not have been moved: tone.mp3")]
    assert Journal(tmp_path / "j").take_saved_notes() == []  # shown once
    w.close()


# --------------------------------------------------------------------------- closing


def two_step_task(window, label="the restore"):
    """Submit a two-step task and wait until step one runs; returns (steps_run, finish_step_one)."""
    steps, started, release = [], threading.Event(), threading.Event()

    def work():
        steps.append(1)
        started.set()
        release.wait(10)  # step one (say, an upload) is still running when the user closes
        procs.check_cancelled()
        steps.append(2)

    window.runner.submit(work, label=label)
    assert started.wait(5)
    return steps, release


def test_closing_asks_and_stops_after_the_current_step(window, monkeypatch):
    steps, release = two_step_task(window)
    window.runner.submit(lambda: steps.append("queued"))  # never starts
    asked = []
    monkeypatch.setattr(mw, "_message", lambda _p, _t, text, **k: asked.append(text) or True)
    window.show()
    window.close()
    assert asked and asked[0].startswith("The restore is still running. Stop it and close?")
    assert window.isVisible()  # waits for the step it's on; the phone is never left half-done
    assert "Stopping" in window.statusBar().currentMessage()
    release.set()
    assert wait_until(lambda: not window.isVisible(), 5000)
    assert wait_until(lambda: not window.runner.busy, 5000)
    assert steps == [1]  # the second step and the queued task never ran
    assert window.runner.join(5)  # the worker thread ended...
    assert window.runner._thread.daemon  # ...and could never have kept the app's process alive


def test_closing_can_be_called_off(window, monkeypatch):
    steps, release = two_step_task(window, label="the upload")
    monkeypatch.setattr(mw, "_message", lambda *a, **k: False)
    window.show()
    window.close()
    assert window.isVisible()
    release.set()
    assert wait_until(lambda: steps == [1, 2] and not window.runner.busy)
    assert not window.runner.cancelled


def test_routine_reads_dont_hold_up_closing(window, monkeypatch):
    started, release = threading.Event(), threading.Event()
    window.runner.submit(lambda: (started.set(), release.wait(10)))  # e.g. a phone listing
    assert started.wait(5)
    asked = []
    monkeypatch.setattr(mw, "_message", lambda *a, **k: asked.append(a) or True)
    window.show()
    window.close()
    assert not window.isVisible() and asked == []
    release.set()


def test_process_exits_while_a_task_is_still_running(tmp_path):
    """Python must not wait for a worker thread at exit (the app used to stay alive)."""
    import subprocess
    import sys
    from pathlib import Path

    import soundmanager

    script = tmp_path / "exit_test.py"
    script.write_text(
        "import threading, time\n"
        "from PySide6.QtCore import QCoreApplication\n"
        "app = QCoreApplication([])\n"
        "from soundmanager.ui.tasks import TaskRunner\n"
        "runner = TaskRunner(print)\n"
        "started = threading.Event()\n"
        "runner.submit(lambda: (started.set(), time.sleep(120)))\n"
        "assert started.wait(10)\n"
        "runner.shutdown()\n"
        "print('closing')\n"
    )
    src = str(Path(soundmanager.__file__).resolve().parents[1])
    env = dict(
        os.environ, PYTHONPATH=os.pathsep.join(filter(None, [src, os.environ.get("PYTHONPATH")]))
    )
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, proc.stderr
    assert "closing" in proc.stdout


def test_phone_app_builds_on_its_own_thread_then_installs_with_phone_steps(window, monkeypatch):
    built, installs = threading.Event(), []
    release = threading.Event()

    def slow_build(kind=None):
        built.set()
        release.wait(10)

    monkeypatch.setattr(companion, "needs_build", lambda *a, **k: True)
    monkeypatch.setattr(companion, "build", slow_build)
    monkeypatch.setattr(companion, "install", lambda dev, apk: installs.append(apk))
    monkeypatch.setattr(mw, "_message", lambda *a, **k: True)
    window.install_phone_app()
    assert built.wait(5)
    assert window.app_runner.busy and not window.media_runner.busy
    # The library keeps working meanwhile (it used to wait for the whole build).
    ran = []
    window.media_runner.submit(lambda: ran.append(1))
    assert wait_until(lambda: ran == [1])
    assert window.media_runner.waiting_text() is None
    assert window.app_runner.waiting_text() == "Waiting for the phone app build to finish…"
    release.set()
    assert wait_until(lambda: installs and not window._app_busy)


def test_invisible_characters_in_phone_names_are_shown(window, monkeypatch):
    sneaky = adb.RemoteFile("/sdcard/Ringtones/tone\u200b.mp3", 1000, 1_700_000_000)
    monkeypatch.setattr(
        adb.AdbDevice,
        "list_dir",
        lambda self, d: [FILE, sneaky] if d.endswith("Ringtones") else [],
    )
    panel, contacts = window.panels[0], window.contacts_panel
    panel.refresh()
    contacts.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 2 and contacts.sound_combo.count() == 3)
    shown = {panel.table.item(r, 0).text() for r in range(2)}
    assert shown == {"tone.mp3", "tone\u27e8U+200B\u27e9.mp3"}
    combo = {contacts.sound_combo.itemText(i) for i in range(contacts.sound_combo.count())}
    assert "tone\u27e8U+200B\u27e9.mp3" in combo


# --------------------------------------------------------------------------- folders and zips


def test_library_imports_folders_and_zips_into_the_folder_shown(window, tmp_path, monkeypatch):
    import zipfile

    from soundmanager import library
    from soundmanager.ui import library_panel as lp

    lib = tmp_path / "lib"
    (lib / "Games").mkdir(parents=True)
    panel = window.library_panel
    panel.refresh()
    assert wait_until(lambda: not window.media_runner.busy)
    panel.folder_filter.set_folders(["Games"])
    panel.folder_filter.setCurrentIndex(panel.folder_filter.findData("Games"))

    imported, shown = [], []

    def fake_import(src, directory, folder="", name=None):
        imported.append((folder, name or src.name, src.read_bytes()))  # temp files go away
        return Path(directory) / folder / (name or src.name)

    monkeypatch.setattr(library, "import_file", fake_import)
    monkeypatch.setattr(lp, "message", lambda _p, title, text, **k: shown.append(text))

    zelda = tmp_path / "Zelda"
    (zelda / "Items").mkdir(parents=True)
    (zelda / "Items" / "rup\u202eee.ogg").write_bytes(b"r")  # imported under its cleaned name
    (zelda / "readme.txt").write_bytes(b"x")
    pack = tmp_path / "Pack.zip"
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("Pack/a.mp3", b"a")
        zf.writestr("../escape.mp3", b"e")

    panel.import_paths([str(zelda), str(pack)])
    assert wait_until(lambda: len(imported) == 2 and not window.media_runner.busy)
    assert imported == [("Games/Zelda/Items", "rupee.ogg", b"r"), ("Games/Pack", "a.mp3", b"a")]
    assert len(shown) == 1 and "readme.txt: not a sound" in shown[0]
    assert "escape.mp3: an unsafe path in the zip" in shown[0]
    assert not (tmp_path / "escape.mp3").exists()


def test_phone_upload_of_a_zip_and_a_folder(window, tmp_path, monkeypatch):
    import zipfile

    files = [FILE, adb.RemoteFile("/sdcard/Ringtones/mix/tone.mp3", 10, 1_700_000_000)]
    monkeypatch.setattr(
        adb.AdbDevice, "list_dir", lambda self, d: files if d.endswith("Ringtones") else []
    )
    panel = window.panels[0]
    panel.refresh()
    assert wait_until(lambda: panel.table.rowCount() == 2 and not window.runner.busy)

    pushed, prompts = [], []

    def fake_push(self, p, d, name=None):
        pushed.append((d, name or p.name, p.read_bytes()))
        return f"{d}/{name or p.name}"

    monkeypatch.setattr(adb.AdbDevice, "push", fake_push)
    monkeypatch.setattr(
        mw, "_message", lambda _p, title, text, **k: prompts.append((title, text)) or True
    )
    mix = tmp_path / "Mix.zip"
    with zipfile.ZipFile(mix, "w") as zf:
        zf.writestr("tone.mp3", b"new tone")  # the phone has mix/tone.mp3: replaced after asking
        zf.writestr("Sub/beep.ogg", b"beep")
        zf.writestr("notes.txt", b"x")
    folder = tmp_path / "Extra"
    folder.mkdir()
    (folder / "beep.ogg").write_bytes(b"other beep")
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    (one / "same.mp3").write_bytes(b"1")
    (two / "same.mp3").write_bytes(b"2")  # same name, same place: saved as "same (2).mp3"

    panel.upload_paths([str(mix), str(folder), str(one / "same.mp3"), str(two / "same.mp3")])
    assert wait_until(lambda: len(pushed) == 5 and not window.runner.busy)
    assert [t for t, _ in prompts] == ["Not audio", "Replace files?"]
    assert "notes.txt: not a sound" in prompts[0][1]
    assert prompts[1][1].endswith("mix/tone.mp3")  # spelled the way the phone has it
    assert pushed == [
        ("/sdcard/Ringtones/mix", "tone.mp3", b"new tone"),
        ("/sdcard/Ringtones/mix/Sub", "beep.ogg", b"beep"),
        ("/sdcard/Ringtones/Extra", "beep.ogg", b"other beep"),
        ("/sdcard/Ringtones", "same.mp3", b"1"),
        ("/sdcard/Ringtones", "same (2).mp3", b"2"),
    ]


def test_drop_accepts_folders(window, tmp_path):
    from PySide6.QtCore import QMimeData, QUrl

    folder = tmp_path / "Sounds"
    folder.mkdir()
    (tmp_path / "a.mp3").write_bytes(b"x")
    data = QMimeData()
    data.setUrls(
        [
            QUrl.fromLocalFile(str(folder)),
            QUrl.fromLocalFile(str(tmp_path / "a.mp3")),
            QUrl.fromLocalFile(str(tmp_path / "missing.mp3")),
            QUrl("https://example.com/x.mp3"),
        ]
    )

    class Event:
        def mimeData(self):
            return data

    assert window.panels[0].table._local_files(Event()) == [str(folder), str(tmp_path / "a.mp3")]
