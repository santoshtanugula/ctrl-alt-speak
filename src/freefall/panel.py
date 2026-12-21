"""The bar's settings panel: speed, voice, standing instructions and wake words.

Right-click the bar -> Settings. Everything is saved at once to the same small
files the commands use (settings.json, voice.json, wake.json), so the panel and
`python -m freefall settings / voice / wake` always agree.

The Qt part only draws; `load_state` and `apply` hold the logic so they can be
tested without a screen.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from . import settings as S

TITLE = "Ctrl+Alt+Speak settings"
SHADOW = 24   # px of clear space round the card for its shadow
SPEED_LABELS = {"deliberate": "Careful", "balanced": "Balanced", "fast": "Fast"}
SPEED_HELP = {"deliberate": "Waits longer for each window to settle. Best for slow apps.",
              "balanced": "The default.",
              "fast": "Moves on as soon as the screen is still. Best for quick apps."}


def load_state(settings_file: Path | None = None, wake_file: Path | None = None,
               voice_file: Path | None = None) -> dict:
    from . import voice as V
    from .audio.wake import WakeWords

    st = S.load(settings_file)
    choice = V.Choice.load(voice_file) if voice_file else V.Choice.load()
    current = "windows" if choice.engine == "windows" else "off" if choice.engine == "off" else choice.voice
    return {"speed": st["action_speed"], "instructions": st["instructions"], "voice": current,
            "wake_words": list(WakeWords.load(wake_file).words), "type_key": st["type_key"]}


def apply(changes: dict, settings_file: Path | None = None, wake_file: Path | None = None,
          voice_file: Path | None = None) -> list[str]:
    """Save what changed. Returns problems in plain words (empty when all is well)."""
    from . import voice as V
    from .audio.wake import WakeWords

    problems: list[str] = []
    if "speed" in changes:
        try:
            S.set_value("action_speed", changes["speed"], settings_file)
        except ValueError as exc:
            problems.append(str(exc))
    if "type_key" in changes:
        try:
            S.set_value("type_key", changes["type_key"] or "off", settings_file)
        except ValueError as exc:
            problems.append(str(exc))
    if "instructions" in changes:
        try:
            S.set_value("instructions", changes["instructions"], settings_file)
        except ValueError as exc:
            problems.append(str(exc))
    if "voice" in changes:
        name = str(changes["voice"]).strip().lower()
        choice = V.Choice.load(voice_file) if voice_file else V.Choice.load()
        if name in ("windows", "off"):
            choice.engine = name
        elif name in V.CATALOGUE:
            choice.engine, choice.voice = "auto", name
            S.set_value("voice", name, settings_file)
        else:
            problems.append(f"unknown voice {name!r}")
        if name in V.CATALOGUE or name in ("windows", "off"):
            choice.save(voice_file)
    if "wake_words" in changes:
        wake = WakeWords.load(wake_file)
        wanted = [w for w in (str(x).strip() for x in changes["wake_words"]) if w]
        if not wanted:
            problems.append("keep at least one wake word, or the bar cannot hear you")
        else:
            added, bad = [], []
            for w in wanted:
                try:
                    added.append(wake.add(w))
                except ValueError as exc:
                    bad.append(f"{w}: {exc}")
            if bad:                              # keep the old words until all the new ones are fine
                problems += bad
            else:
                for old in list(wake.words):
                    if old not in added:
                        wake.remove(old)
                wake.save()
    return problems


# ------------------------------------------------------------------- the panel
def make_panel(host, on_changed: Callable[[dict], None] | None = None):
    """Build the panel window (PySide6). `host` is the GlassBar it opens under."""
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt

    from . import skin
    from . import voice as V
    from .bar import _give_back, _load_font
    from .orb import window_in_front

    head, body = _load_font("Bricolage-700"), _load_font("Instrument-500")
    css = f"""
    QWidget#card {{ background: rgba(14,18,44,244); border: 1px solid rgba(107,77,255,150); border-radius: 22px; }}
    QLabel {{ color: #EDF0F7; font-family: '{body}'; font-size: 14px; background: transparent; }}
    QLabel#title {{ font-family: '{head}'; font-size: 20px; }}
    QLabel#section {{ color: #969EC4; font-size: 12px; letter-spacing: 1px; }}
    QLabel#help, QLabel#note {{ color: #969EC4; font-size: 12px; }}
    QLabel#note {{ color: #19C99A; }}
    QPushButton {{ color: #EDF0F7; background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,30);
                   border-radius: 15px; padding: 6px 14px; font-family: '{body}'; font-size: 14px; }}
    QPushButton:hover {{ background: rgba(107,77,255,70); }}
    QPushButton:checked {{ background: #6B4DFF; border-color: #8C75FF; }}
    QPushButton#primary {{ background: #19C99A; color: #0B0E24; border: none; font-weight: 600; }}
    QPushButton#ghost {{ background: transparent; border: none; color: #969EC4; }}
    QComboBox, QLineEdit, QPlainTextEdit {{ color: #EDF0F7; background: rgba(255,255,255,10);
                   border: 1px solid rgba(255,255,255,34); border-radius: 12px; padding: 7px 10px;
                   font-family: '{body}'; font-size: 14px; selection-background-color: #6B4DFF; }}
    QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border-color: #6B4DFF; }}
    QComboBox QAbstractItemView {{ background: #141A3A; color: #EDF0F7; selection-background-color: #6B4DFF;
                   border: 1px solid #6B4DFF; }}
    """

    class Panel(QtWidgets.QWidget):
        def __init__(self):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
            self.setWindowTitle(TITLE)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setStyleSheet(css)
            self.back_to = None
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)   # room for the soft shadow
            card = QtWidgets.QWidget(self)
            card.setObjectName("card")
            glow = QtWidgets.QGraphicsDropShadowEffect(card)
            glow.setBlurRadius(42)
            glow.setOffset(0, 10)
            glow.setColor(QtGui.QColor(11, 14, 36, 120))
            card.setGraphicsEffect(glow)
            outer.addWidget(card)
            lay = QtWidgets.QVBoxLayout(card)
            lay.setContentsMargins(24, 20, 24, 20)
            lay.setSpacing(8)

            top = QtWidgets.QHBoxLayout()
            title = QtWidgets.QLabel("Settings")
            title.setObjectName("title")
            top.addWidget(title)
            top.addStretch(1)
            close = QtWidgets.QPushButton("✕")
            close.setObjectName("ghost")
            close.clicked.connect(self.done)
            top.addWidget(close)
            lay.addLayout(top)

            def section(text):
                lab = QtWidgets.QLabel(text.upper())
                lab.setObjectName("section")
                lay.addSpacing(6)
                lay.addWidget(lab)

            section("Speed")
            row = QtWidgets.QHBoxLayout()
            self.speed_buttons = {}
            group = QtWidgets.QButtonGroup(self)
            for key, label in SPEED_LABELS.items():
                b = QtWidgets.QPushButton(label)
                b.setCheckable(True)
                group.addButton(b)
                b.clicked.connect(lambda _=False, k=key: self.pick_speed(k))
                row.addWidget(b)
                self.speed_buttons[key] = b
            row.addStretch(1)
            lay.addLayout(row)
            self.speed_help = QtWidgets.QLabel("")
            self.speed_help.setObjectName("help")
            lay.addWidget(self.speed_help)

            section("Voice")
            vrow = QtWidgets.QHBoxLayout()
            self.voice = QtWidgets.QComboBox()
            for name, about in V.CATALOGUE.items():
                self.voice.addItem(f"{about}", name)
            self.voice.addItem("Windows voice (built in)", "windows")
            self.voice.addItem("Silent (show answers only)", "off")
            self.voice.currentIndexChanged.connect(lambda _i: self.save({"voice": self.voice.currentData()}))
            vrow.addWidget(self.voice, 1)
            hear = QtWidgets.QPushButton("Hear it")
            hear.clicked.connect(self.hear)
            vrow.addWidget(hear)
            lay.addLayout(vrow)

            section("Wake words")
            self.wake = QtWidgets.QLineEdit()
            self.wake.setPlaceholderText("chotu, mama")
            self.wake.editingFinished.connect(self.save_wake)
            lay.addWidget(self.wake)
            whelp = QtWidgets.QLabel("Separate words with commas. Say one, then your task.")
            whelp.setObjectName("help")
            lay.addWidget(whelp)

            section("Type key")
            krow = QtWidgets.QHBoxLayout()
            self.key = QtWidgets.QLineEdit()
            self.key.setPlaceholderText("Ctrl + Space")
            self.key.setFixedWidth(170)
            self.key.editingFinished.connect(self.save_key)
            krow.addWidget(self.key)
            khelp = QtWidgets.QLabel("Opens the type box from any app. “off” for none.")
            khelp.setObjectName("help")
            khelp.setWordWrap(True)                # it was cut off at "“off” for"
            krow.addWidget(khelp, 1)
            lay.addLayout(krow)

            section("Always remember")
            self.instructions = QtWidgets.QPlainTextEdit()
            self.instructions.setPlaceholderText("e.g. Write in British English. Never close my browser tabs.")
            self.instructions.setFixedHeight(84)
            lay.addWidget(self.instructions)

            bottom = QtWidgets.QHBoxLayout()
            self.note = QtWidgets.QLabel("")
            self.note.setObjectName("note")
            bottom.addWidget(self.note, 1)
            done = QtWidgets.QPushButton("Done")
            done.setObjectName("primary")
            done.clicked.connect(self.done)
            bottom.addWidget(done)
            lay.addSpacing(6)
            lay.addLayout(bottom)
            self.setFixedWidth(460 + 2 * SHADOW)
            self._loading = False

        # -------------------------------------------------------------- state
        def fill(self):
            self._loading = True
            st = load_state()
            self.speed_buttons.get(st["speed"], self.speed_buttons["balanced"]).setChecked(True)
            self.speed_help.setText(SPEED_HELP.get(st["speed"], ""))
            i = self.voice.findData(st["voice"])
            self.voice.setCurrentIndex(max(0, i))
            self.wake.setText(", ".join(st["wake_words"]))
            self.instructions.setPlainText(st["instructions"])
            shown = S.parse_key(st["type_key"]) if st["type_key"] not in ("off", "none", "") else None
            self.key.setText(shown[2] if shown else st["type_key"])     # "Ctrl + Space", as the bar says it
            self.note.setText("")
            self._loading = False

        def save(self, changes: dict):
            if self._loading:
                return
            problems = apply(changes)
            self.note.setStyleSheet("color:#E5476B;" if problems else "")
            self.note.setText(problems[0] if problems else "Saved")
            if not problems and on_changed:
                on_changed(changes)

        def pick_speed(self, key):
            self.speed_help.setText(SPEED_HELP.get(key, ""))
            self.save({"speed": key})

        def save_wake(self):
            words = [w.strip() for w in self.wake.text().split(",") if w.strip()]
            if words != load_state()["wake_words"]:
                self.save({"wake_words": words})

        def save_key(self):
            text = self.key.text().strip().lower().replace(" ", "") or "off"
            if text != load_state()["type_key"]:
                self.save({"type_key": text})

        def hear(self):                       # the user asked to hear it: the only sound the panel makes
            if on_changed:
                on_changed({"hear": self.voice.currentData()})

        # ------------------------------------------------------------- window
        def open_panel(self):
            self.fill()
            if not self.isVisible():
                self.back_to = window_in_front()
                if self.back_to in host.w.handles():
                    self.back_to = host.had_keyboard
            bar = host.w
            self.adjustSize()
            x = bar.x() + bar.width() // 2 - self.width() // 2
            self.move(x, bar.y() + bar.height() - skin.PAD + 8 - SHADOW)
            self.show()
            if not host.show_in_capture:
                try:
                    import ctypes

                    ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x11)
                except Exception:
                    pass
            self.raise_()
            self.activateWindow()

        def done(self):
            text = self.instructions.toPlainText().strip()
            if text != load_state()["instructions"]:
                self.save({"instructions": text})
            self.save_wake()
            self.save_key()
            self.hide()
            _give_back(self.back_to)

        def keyPressEvent(self, e):
            if e.key() == Qt.Key_Escape:
                self.done()
            else:
                super().keyPressEvent(e)

    QtCore.QCoreApplication.instance()   # the bar's app must already exist
    return Panel()
