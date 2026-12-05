"""“Connect over Wi-Fi” dialog: pair with and connect to a phone using wireless debugging."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import wifi
from .common import error_text
from .tasks import TaskRunner

STEPS = (
    "1. Make sure the phone and this PC are on the same Wi-Fi. Only do this on a network "
    "you trust, like your home Wi-Fi.\n"
    "2. On the phone: Settings › Developer options › Wireless debugging. Turn it on.\n"
    "3. First time only: tap “Pair device with pairing code” and type the code below.\n"
    "   Already paired? Leave the code empty.\n\n"
    "To stop, turn Wireless debugging off. The phone also turns it off when it leaves this "
    "Wi-Fi network."
)
TYPE_ADDRESS = "Type the address instead…"


class WifiDialog(QDialog):
    def __init__(self, parent, on_connected: Callable[[str], None]):
        super().__init__(parent)
        self.setWindowTitle("Connect phone over Wi-Fi")
        self.setMinimumWidth(520)
        self.on_connected = on_connected
        self.found: list[wifi.WifiPhone] = []
        self.runner = TaskRunner(self._failed, self, name="wifi")

        steps = QLabel(STEPS)
        steps.setTextFormat(Qt.TextFormat.PlainText)
        steps.setWordWrap(True)

        self.phone_combo = QComboBox()
        self.phone_combo.currentIndexChanged.connect(lambda _: self._update())
        self.search_button = QPushButton("Search again")
        self.search_button.clicked.connect(self.search)
        phone_row = QHBoxLayout()
        phone_row.addWidget(self.phone_combo, 1)
        phone_row.addWidget(self.search_button)

        self.address_edit = QLineEdit()
        self.address_edit.setPlaceholderText("e.g. 192.168.1.20:37099")
        self.address_edit.setMaxLength(64)
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("6 digits, first time only")
        self.code_edit.setMaxLength(6)
        self.code_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))

        self.form = form = QFormLayout()
        form.addRow("Phone:", phone_row)
        form.addRow("Address:", self.address_edit)
        form.addRow("Pairing code:", self.code_edit)

        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)

        self.connect_button = QPushButton("Connect")
        self.connect_button.setDefault(True)
        self.connect_button.clicked.connect(self.connect_phone)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.connect_button)
        buttons.addWidget(close)

        layout = QVBoxLayout(self)
        layout.addWidget(steps)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)

        self._fill([])
        self.search()

    # ------------------------------------------------------------------ state

    def _selected(self) -> wifi.WifiPhone | None:
        i = self.phone_combo.currentIndex()
        return self.found[i] if 0 <= i < len(self.found) else None

    def _fill(self, found: list[wifi.WifiPhone]) -> None:
        previous = self._selected()
        self.found = found
        self.phone_combo.blockSignals(True)
        self.phone_combo.clear()
        for p in found:
            self.phone_combo.addItem(p.label)
        self.phone_combo.addItem(TYPE_ADDRESS)
        hosts = [p.host for p in found]
        if previous is not None and previous.host in hosts:
            self.phone_combo.setCurrentIndex(hosts.index(previous.host))
        self.phone_combo.blockSignals(False)
        self._update()

    def _update(self) -> None:
        busy = self.runner.busy
        typing = self._selected() is None
        self.form.setRowVisible(self.address_edit, typing)
        for w in (
            self.phone_combo,
            self.search_button,
            self.address_edit,
            self.code_edit,
            self.connect_button,
        ):
            w.setEnabled(not busy)

    def _working(self, text: str) -> None:
        self.status_label.setText(text)
        self._update()

    # ------------------------------------------------------------------ actions

    def search(self) -> None:
        if self.runner.busy:
            return

        def done(found):
            self._fill(found)
            if found:
                self.status_label.setText("")
            else:
                self.status_label.setText(
                    "No phone found yet. Turn on Wireless debugging (and open the pairing "
                    "code if this is the first time), then press Search again, or type the "
                    "address shown on the phone."
                )
            self._update()

        # Status first: a task that finishes instantly calls back before submit() returns.
        self._working("Looking for phones on this Wi-Fi…")
        self.runner.submit(wifi.find_phones, done)
        self._update()

    def connect_phone(self) -> None:
        if self.runner.busy:
            return
        phone, typed, code = self._selected(), self.address_edit.text(), self.code_edit.text()
        if code and len(code) != 6:
            self.status_label.setText("The pairing code is the 6 digits shown on the phone.")
            return

        def done(serial: str):
            self.code_edit.clear()  # a pairing code only works once
            self._update()
            self.on_connected(serial)
            self.accept()

        self._working("Pairing…" if code else "Connecting…")
        self.runner.submit(lambda: wifi.connect_phone(phone, typed, code), done)
        if self.runner.busy:
            self._update()

    def _failed(self, exc: BaseException) -> None:
        self.status_label.setText(error_text(exc))
        if str(exc) == wifi.PAIRED_NO_ADDRESS:
            self.code_edit.clear()
            self.phone_combo.setCurrentIndex(self.phone_combo.count() - 1)  # type the address
        self._update()

    def done(self, result: int) -> None:  # closing: don't leave a worker running
        self.runner.shutdown()
        super().done(result)
