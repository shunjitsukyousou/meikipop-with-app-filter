# meikipop/gui/games_tab.py
"""Settings > Games: the text hook, the character counter and NihongoTracker."""
import logging
import threading

from PyQt6.QtCore import Qt, QObject, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressDialog,
                             QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from meikipop.config.config import config, IS_WINDOWS
from meikipop.hook import setup
from meikipop.hook.games import HOOK, OCR_ONLY, UNSET
from meikipop.reading.tracker import DEFAULT_URL, Tracker, normal_url

logger = logging.getLogger(__name__)

MODES = {UNSET: "OCR (not hooked)", HOOK: "Hook when it starts", OCR_ONLY: "OCR only (never hook)"}


class _Relay(QObject):
    """Carries results of a worker thread to the GUI thread."""
    progress = pyqtSignal(int, int)
    done = pyqtSignal(str, str)  # folder, error


class GamesTab(QWidget):
    COL_NAME, COL_MODE, COL_BOX, COL_TODAY = range(4)

    def __init__(self, reading, form_layouts: list, parent=None):
        super().__init__(parent)
        self.reading = reading
        layout = QVBoxLayout(self)

        # --- text hook ---
        hook_group = QGroupBox("Read Text From Games (LunaHook)")
        hook_layout = QFormLayout()
        form_layouts.append(hook_layout)
        self.hook_check = QCheckBox()
        self.hook_check.setChecked(config.text_hook)
        self.hook_check.setToolTip("Looks up the exact text of the game. OCR still finds the word under the mouse, "
                                   "and is used when no hooked text fits.")
        hook_layout.addRow("Use Hooked Text:", self.hook_check)

        files = QWidget()
        files_layout = QHBoxLayout(files)
        files_layout.setContentsMargins(0, 0, 0, 0)
        self.files_status = QLabel()
        self.folder_button = QPushButton("Choose Folder…")
        self.folder_button.setToolTip("Use the LunaHook files of a LunaTranslator 12 that you already have.")
        self.folder_button.clicked.connect(self._choose_folder)
        self.download_button = QPushButton("Download")
        self.download_button.setToolTip(f"Downloads LunaTranslator {setup.VERSION} from GitHub (64 MB), checks it, "
                                        f"and keeps only the LunaHook files (about 6 MB).")
        self.download_button.clicked.connect(self._download)
        files_layout.addWidget(self.files_status, 1)
        files_layout.addWidget(self.folder_button)
        files_layout.addWidget(self.download_button)
        hook_layout.addRow("LunaHook Files:", files)
        hook_group.setLayout(hook_layout)
        layout.addWidget(hook_group)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: gray;")
        layout.addWidget(self.hint)

        # --- games ---
        self.games_group = QGroupBox("Games")
        games_layout = QVBoxLayout(self.games_group)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Game", "Text", "Text Box", "Characters Today"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(130)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Stretch)
        for column in (self.COL_MODE, self.COL_BOX, self.COL_TODAY):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        games_layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.forget_button = QPushButton("Forget Saved Text")
        self.forget_button.setToolTip("Finds the right text again the next time you play.")
        self.forget_button.clicked.connect(self._forget_text)
        self.box_button = QPushButton("Remove Text Box")
        self.box_button.clicked.connect(self._remove_box)
        self.remove_button = QPushButton("Remove Game")
        self.remove_button.clicked.connect(self._remove_game)
        for button in (self.forget_button, self.box_button, self.remove_button):
            buttons.addWidget(button)
        buttons.addStretch()
        games_layout.addLayout(buttons)
        layout.addWidget(self.games_group, 1)

        # --- counter and tracker ---
        count_group = QGroupBox("Character Counter")
        count_layout = QFormLayout()
        form_layouts.append(count_layout)
        self.count_check = QCheckBox()
        self.count_check.setChecked(config.count_characters)
        self.count_check.setToolTip("Counts the kana and kanji that you read in the games above. Repeated, backlog "
                                    "and skipped lines do not count.\nWithout a hook, draw the text box once: "
                                    "tray icon → Game → Draw Text Box.")
        count_layout.addRow("Count Characters:", self.count_check)
        self.tracker_check = QCheckBox()
        self.tracker_check.setChecked(config.tracker_sync)
        self.tracker_check.setToolTip("Adds the characters and the number of lookups to the open play session. "
                                      "Words are never sent, and a log is never created.")
        self.tracker_check.toggled.connect(self._update_tracker_state)
        count_layout.addRow("Send to NihongoTracker:", self.tracker_check)
        address = QWidget()
        address_layout = QHBoxLayout(address)
        address_layout.setContentsMargins(0, 0, 0, 0)
        self.url_edit = QLineEdit(config.tracker_url)
        self.url_edit.setPlaceholderText(DEFAULT_URL)
        self.test_button = QPushButton("Test")
        self.test_button.clicked.connect(self._test_tracker)
        address_layout.addWidget(self.url_edit, 1)
        address_layout.addWidget(self.test_button)
        self.address = address
        count_layout.addRow("NihongoTracker Address:", address)
        self.tracker_status = QLabel()
        self.tracker_status.setWordWrap(True)
        count_layout.addRow("", self.tracker_status)
        count_group.setLayout(count_layout)
        layout.addWidget(count_group)

        if not IS_WINDOWS:
            for widget in (hook_group, self.games_group, count_group):
                widget.setEnabled(False)
        self._update_files_status()
        self._update_tracker_state()
        self.refresh()

    # ── LunaHook files ───────────────────────────────────────────────────────
    def _update_files_status(self):
        ready = setup.is_ready(config.lunahook_dir)
        self.files_status.setText("✓ Ready" if ready else "Not installed")
        self.files_status.setToolTip(config.lunahook_dir)
        self.download_button.setText("Re-download" if ready else "Download")
        if not IS_WINDOWS:
            self.hint.setText("Reading games works only on Windows.")
        elif ready:
            hotkey = config.hook_hotkey or "tray icon → Game → Hook Focused Game"
            self.hint.setText(f"Start a game and press {hotkey}. From then on, meikipop hooks it when it starts. "
                              f"Hooking puts a DLL into the game, so set games with anti-cheat to “OCR only”.")
        else:
            self.hint.setText("The hook needs files of LunaTranslator. meikipop downloads them only when you click "
                              "Download. Some antivirus programs warn about them, because they enter the game's "
                              "process to read its text.")

    def _installed(self, folder: str):
        config.lunahook_dir = folder
        config.save()
        self.reading.hook.restart()  # stops the helper, so the old files are free
        setup.remove_old(folder)
        self._update_files_status()

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose the LunaTranslator folder", "")
        if not folder:
            return
        try:
            self._installed(setup.use_folder(folder))
        except (setup.SetupError, OSError) as e:
            QMessageBox.warning(self, "LunaHook", str(e))

    def _download(self):
        progress = QProgressDialog("Downloading LunaTranslator…", "Cancel", 0, 100, self)
        progress.setWindowTitle("LunaHook")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        stop = threading.Event()
        progress.canceled.connect(stop.set)
        relay = _Relay(self)

        def show_progress(done, total):
            progress.setValue(int(done * 100 / total))
            progress.setLabelText("Checking the files…" if done >= total else
                                  f"Downloading LunaTranslator… {done / 1048576:.0f} / {total / 1048576:.0f} MB")

        def finished(folder, error):
            progress.close()
            if folder:
                self._installed(folder)
            elif error:
                QMessageBox.warning(self, "LunaHook", f"LunaHook was not installed.\n{error}")

        relay.progress.connect(show_progress)
        relay.done.connect(finished)

        def work():
            try:
                relay.done.emit(setup.download(progress=relay.progress.emit, stop=stop), "")
            except setup.Cancelled:
                relay.done.emit("", "")
            except Exception as e:
                logger.warning(f"LunaHook setup failed: {e}")
                relay.done.emit("", str(e))

        threading.Thread(target=work, daemon=True, name="LunaHookDownload").start()
        progress.show()

    # ── games ────────────────────────────────────────────────────────────────
    def refresh(self):
        self.table.setRowCount(0)
        for game in self.reading.games.all():
            row = self.table.rowCount()
            self.table.insertRow(row)
            name = QTableWidgetItem(game.name)
            name.setToolTip(game.path)
            name.setData(Qt.ItemDataRole.UserRole, game.path)
            self.table.setItem(row, self.COL_NAME, name)
            mode = QComboBox()
            for key, text in MODES.items():
                mode.addItem(text, key)
            mode.setCurrentIndex(mode.findData(game.mode))
            mode.currentIndexChanged.connect(
                lambda _, combo=mode, path=game.path: self._set_mode(path, combo.currentData()))
            self.table.setCellWidget(row, self.COL_MODE, mode)
            self.table.setItem(row, self.COL_BOX, QTableWidgetItem("✓" if game.box else "—"))
            self.table.setItem(row, self.COL_TODAY, QTableWidgetItem(f"{self.reading.counts.today(game.path):,}"))
        self._update_buttons()

    def _selected_game(self):
        rows = self.table.selectionModel().selectedRows()
        return self.reading.games.get(self.table.item(rows[0].row(), self.COL_NAME)
                                      .data(Qt.ItemDataRole.UserRole)) if rows else None

    def _update_buttons(self):
        game = self._selected_game()
        self.forget_button.setEnabled(bool(game and game.stream))
        self.box_button.setEnabled(bool(game and game.box))
        self.remove_button.setEnabled(bool(game))

    def _set_mode(self, path, mode):
        if mode == OCR_ONLY:
            self.reading.hook.set_ocr_only(path, True)
        elif mode == UNSET:
            self.reading.hook.forget(path)
        else:
            self.reading.games.update(path, mode=HOOK)
        # Not refresh(): it would delete the combo box that sent this signal.
        self._update_buttons()

    def _forget_text(self):
        game = self._selected_game()
        if game:
            self.reading.games.update(game.path, stream=None, chosen_by_user=False, needs_pc_hooks=False)
            self.reading.hook.search_again(game.path)
            self._update_buttons()

    def _remove_box(self):
        game = self._selected_game()
        if game:
            self.reading.games.update(game.path, box=None)
            self.refresh()

    def _remove_game(self):
        game = self._selected_game()
        if game:
            self.reading.games.update(game.path, box=None)
            self.reading.hook.forget(game.path)
            self.refresh()

    # ── NihongoTracker ───────────────────────────────────────────────────────
    def _update_tracker_state(self):
        on = self.tracker_check.isChecked()
        self.address.setEnabled(on)
        self.tracker_status.setText(self.reading.tracker.last_result if on else "")

    def _test_tracker(self):
        self.tracker_status.setText("Asking…")
        self.tracker_status.repaint()
        self.tracker_status.setText(Tracker.test(self.url_edit.text() or DEFAULT_URL))

    def problem(self) -> str:
        """Why these settings cannot be saved, or ''."""
        if self.tracker_check.isChecked() and normal_url(self.url_edit.text() or DEFAULT_URL) is None:
            return f"The NihongoTracker address must be on this computer, such as {DEFAULT_URL}."
        return ""

    def save(self):
        """Copies the controls into the config. The caller saves the file."""
        was_on = config.text_hook
        config.text_hook = self.hook_check.isChecked()
        config.count_characters = self.count_check.isChecked()
        config.tracker_sync = self.tracker_check.isChecked()
        config.tracker_url = normal_url(self.url_edit.text() or DEFAULT_URL) or DEFAULT_URL
        if was_on and not config.text_hook:
            self.reading.hook.restart()
