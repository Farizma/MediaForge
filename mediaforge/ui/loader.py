"""Reads media files with ffprobe off the UI thread, so adding a folder or big files never freezes the window."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal

from ..core.probe import probe

WORKERS = 4


class Loader(QObject):
    """start() takes paths in; item() fires once per path, in order, on the UI thread; finished() when all are read.
    Paths added while it is busy join the same batch, so the counts keep growing instead of restarting."""
    item = Signal(str, object)                  # path, MediaInfo or None
    progress = Signal(int, int)                 # read so far, total in this batch
    finished = Signal(bool)                     # True if it was cancelled
    _result = Signal(str, object, int)          # worker thread -> UI thread

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._todo: list = []
        self._ffprobe: str | None = None
        self._total = self._read = 0
        self._running = self._cancel = False
        self._result.connect(self._on_result)

    @property
    def busy(self) -> bool:
        return self._running

    def start(self, paths: list, ffprobe: str | None) -> None:
        if not paths:
            return
        self._todo += paths
        self._total += len(paths)
        self._ffprobe = ffprobe
        self.progress.emit(self._read, self._total)
        if not self._running:
            self._running, self._cancel = True, False
            self._launch()

    def cancel(self) -> None:
        self._cancel = True

    def _launch(self) -> None:
        batch, self._todo = self._todo, []
        threading.Thread(target=self._work, args=(batch, self._ffprobe), daemon=True).start()

    def _work(self, batch: list, ffprobe: str | None) -> None:
        with ThreadPoolExecutor(WORKERS) as pool:
            for path, info in zip(batch, pool.map(lambda p: probe(ffprobe, p), batch)):
                if self._cancel:
                    pool.shutdown(wait=False, cancel_futures=True)
                    break
                self._result.emit(path, info, len(batch))
        self._result.emit("", None, -1)         # end of this batch

    def _on_result(self, path: str, info, n: int) -> None:
        if n >= 0:
            if not self._cancel:
                self._read += 1
                self.item.emit(path, info)
                self.progress.emit(self._read, self._total)
            return
        if self._todo and not self._cancel:
            self._launch()
            return
        cancelled = self._cancel
        self._todo.clear()
        self._total = self._read = 0
        self._running = self._cancel = False
        self.finished.emit(cancelled)
