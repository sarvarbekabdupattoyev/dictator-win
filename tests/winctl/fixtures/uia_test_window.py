"""A small Qt window for the UI Automation parity tests: python uia_test_window.py <title>.

Prints `ready` once shown and runs until stdin closes. It is its own process because UI Automation calls into a
window must not wait on the thread that makes them.
"""
from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)


def main() -> None:
    title = sys.argv[1]
    app = QApplication(sys.argv[:1])
    window = QMainWindow()
    window.setWindowTitle(title)
    box = QWidget()
    layout = QVBoxLayout(box)
    label = QLabel("Parity label")
    field = QLineEdit("hello")
    field.setAccessibleName("Name field")
    secret = QLineEdit("topsecret")
    secret.setEchoMode(QLineEdit.EchoMode.Password)
    secret.setAccessibleName("Secret field")
    button = QPushButton("Press me")
    check = QCheckBox("Check me")
    check.setChecked(True)
    off = QPushButton("Off")
    off.setEnabled(False)
    combo = QComboBox()
    combo.addItems(["Alpha", "Beta", "Gamma"])
    combo.setAccessibleName("Choice")
    items = QListWidget()
    items.addItems([f"Item {i}" for i in range(60)])
    items.setAccessibleName("Items")
    items.setMaximumHeight(90)
    slider = QSlider()
    slider.setOrientation(slider.orientation().Horizontal)
    slider.setRange(0, 100)
    slider.setAccessibleName("Level")
    for w in (label, field, secret, button, check, off, combo, items, slider):
        layout.addWidget(w)
    window.setCentralWidget(box)
    menu = window.menuBar().addMenu("File")
    menu.addAction("Open")
    window.resize(360, 520)
    window.show()
    done = threading.Event()

    def watch_stdin() -> None:
        sys.stdin.read()
        done.set()

    threading.Thread(target=watch_stdin, daemon=True).start()
    timer = QTimer()
    timer.timeout.connect(lambda: app.quit() if done.is_set() else None)
    timer.start(100)
    QTimer.singleShot(300, lambda: print("ready", flush=True))
    app.exec()


main()
