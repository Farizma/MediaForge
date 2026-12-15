"""Shared shell for the two ffmpeg screens: file list on the left, options on the right, one action bar."""
from __future__ import annotations

import re

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QVBoxLayout, QWidget

from ...core import binaries
from ..kit import ActionBar, AdaptiveSplit, Button, DropList, Label, Page, ProgressBar, alert
from ..loader import Loader
from ..kit.theme import SPACE, theme

MEDIA_FILTER = ("Media files (*.mp4 *.mkv *.webm *.mov *.avi *.flv *.wmv *.m4v *.ts *.mts *.3gp "
                "*.mp3 *.m4a *.aac *.flac *.wav *.ogg *.opus *.wma *.gif);;All files (*)")
MEDIA_EXT = frozenset(re.findall(r"\*(\.\w+)", MEDIA_FILTER.split(";;")[0]))     # for files found in dropped folders


class ToolPage(Page):
    notice = Signal(str, str)         # message, kind -> a toast
    jobs_added = Signal(int)
    encoder_fields = ("video_codec", "audio_codec")

    def __init__(self, title: str, subtitle: str, settings, manager, action: str, icon: str) -> None:
        super().__init__(title, subtitle)
        self.settings, self.manager = settings, manager
        self.actions = ActionBar(action, icon)
        self.actions.primary.clicked.connect(self.add_to_queue)
        self._encoders: frozenset = frozenset()

    def finish(self, left: QWidget, right: QWidget) -> None:
        self.add(AdaptiveSplit(left, right))
        self.add(self.actions)

    def file_panel(self, title: str, reorder: bool = False, extra_rows: tuple = ()) -> QWidget:
        """The input list with Add / Remove / Clear (and any extra button rows) and an info line."""
        self.files = DropList(reorder=reorder)
        self.files.files_dropped.connect(self.add_files)
        self.files.currentItemChanged.connect(lambda *_: self.files_changed())     # selecting a file updates info + preview
        self.info = Label("", "callout", "label2", wrap=True)
        rows = [(("Add files", "file-plus", "secondary", self._browse), ("Add folder", "folder", "secondary", self._browse_folder),
                 ("Remove", "minus", "plain", self._remove), ("Clear", "x", "plain", self._clear)), *extra_rows]
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.px(SPACE["s"]))
        lay.addWidget(Label(title, "footnote", "label2"))
        lay.addWidget(self.files)
        for spec in rows:
            row = QHBoxLayout()
            for text, icon, kind, slot in spec:
                b = Button(text, icon, kind)
                b.clicked.connect(slot)
                row.addWidget(b)
            row.addStretch(1)
            lay.addLayout(row)
        lay.addWidget(self._load_strip())
        lay.addWidget(self.info)
        return panel

    def _load_strip(self) -> QWidget:
        """Shown only while files are being read: what is happening, a bar, and a way out."""
        self.loader = Loader(self)
        self.load_text, self.load_bar = Label("", "callout", "label2"), ProgressBar()
        cancel = Button("Cancel", "x", "plain")
        cancel.clicked.connect(self.loader.cancel)
        strip = QWidget()
        lay = QVBoxLayout(strip)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.px(SPACE["xs"]))
        top = QHBoxLayout()
        top.addWidget(self.load_text, 1)
        top.addWidget(cancel)
        lay.addLayout(top)
        lay.addWidget(self.load_bar)
        strip.hide()
        self._strip = strip
        self.loader.progress.connect(self._on_load_progress)
        self.loader.item.connect(self.file_read)
        self.loader.finished.connect(self._on_load_done)
        return strip

    def _on_load_progress(self, read: int, total: int) -> None:
        self._strip.show()
        self.load_text.setText(f"Reading file {min(read + 1, total)} of {total}...")
        self.load_bar.setValue(100 * read / max(total, 1))

    def _on_load_done(self, cancelled: bool) -> None:
        self._strip.hide()
        self.load_bar.setValue(0)
        self.files_loaded(cancelled)

    def read_files(self, paths: list) -> None:
        """Probe paths in the background; file_read() gets each result, files_loaded() runs at the end."""
        self.loader.start(paths, self._ffprobe())

    def still_reading(self) -> bool:
        if self.loader.busy:
            alert(self, "Still reading files", "Wait for the files to finish loading, or press Cancel.")
        return self.loader.busy

    def file_read(self, path: str, info) -> None: raise NotImplementedError
    def files_loaded(self, cancelled: bool) -> None: raise NotImplementedError

    # -- files
    def _paths(self) -> list[str]:
        from PySide6.QtCore import Qt
        return [self.files.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.files.count())]

    def _browse(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select media files", "", MEDIA_FILTER)
        if paths:
            self.add_files(paths)

    def _browse_folder(self) -> None:
        """Every media file inside the chosen folder, subfolders included (same scan as dropping a folder)."""
        from ..dropzone import MAX_FOUND, expand
        folder = QFileDialog.getExistingDirectory(self, "Select a folder of media files")
        if not folder:
            return
        found = expand([folder])
        if not found:
            alert(self, "No media files", "That folder has no media files in it.")
            return
        self.add_files(found)
        if len(found) >= MAX_FOUND:
            alert(self, "Folder limit", f"Only the first {MAX_FOUND} media files were added.")

    def _remove(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self.files_changed()

    def _clear(self) -> None:
        self.files.clear()
        self.files_changed()

    # -- binaries
    def _ffmpeg(self) -> str | None:
        return binaries.find("ffmpeg", self.settings.ffmpeg_path)

    def _ffprobe(self) -> str | None:
        return binaries.find("ffprobe", self.settings.ffprobe_path)

    def refresh_binaries(self) -> None:
        """Grey out encoders this ffmpeg build doesn't have."""
        ff = self._ffmpeg()
        self._encoders = binaries.encoders(ff) if ff else frozenset()
        for name in self.encoder_fields:
            picker = self.form.ctl[name]
            for i in range(picker.count()):
                code = picker.itemData(i)
                ok = not self._encoders or code in ("copy", "none") or code in self._encoders
                picker.setItemEnabled(i, ok, "" if ok else "Not available in your ffmpeg build")
        self.refresh()

    # -- to implement
    def add_files(self, paths: list) -> None: raise NotImplementedError
    def files_changed(self) -> None: raise NotImplementedError
    def refresh(self) -> None: raise NotImplementedError
    def add_to_queue(self) -> None: raise NotImplementedError
