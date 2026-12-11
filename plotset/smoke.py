"""Exercise the installed desktop app with a supplied drawing."""

from __future__ import annotations

import time
import traceback
from pathlib import Path
from typing import TYPE_CHECKING

from pypdf import PdfReader
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from .documents import write_book, write_separate

if TYPE_CHECKING:
    from .app import MainWindow


def _import_drawing(app: QApplication, window: MainWindow, source: Path) -> None:
    from .app import LayoutDialog

    notices = []
    loop = QEventLoop()
    deadline = time.monotonic() + 150
    timer = QTimer(interval=25)

    def check_import() -> None:
        modal = app.activeModalWidget()
        if isinstance(modal, LayoutDialog):
            modal.accept()
            return
        if isinstance(modal, QMessageBox):
            notices.append(
                "\n".join(filter(None, (modal.text(), modal.informativeText(), modal.detailedText())))
            )
            modal.reject()
            return
        if modal is not None:
            notices.append(f'Unexpected dialog "{modal.windowTitle()}".')
            modal.close()
        if window.job is None or time.monotonic() >= deadline:
            loop.quit()

    window.import_files([source])
    if window.job is None:
        raise RuntimeError("The import worker did not start.")
    timer.timeout.connect(check_import)
    timer.start()
    try:
        loop.exec()
    finally:
        timer.stop()
    if window.job is not None:
        raise RuntimeError("The import worker did not finish within 150 seconds.")
    if notices:
        raise RuntimeError("\n".join(notices))


def _check_preview(window: MainWindow, index: int) -> None:
    window.sheet_list.setCurrentRow(index)
    pixmap = window.preview.paper.pixmap()
    if pixmap.isNull():
        raise RuntimeError(f"Sheet {index + 1} did not render in the preview.")
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_Grayscale8)
    pixels = image.constBits()
    stride, width = image.bytesPerLine(), image.width()
    if not any(
        min(pixels[start : start + width]) < 235
        for start in range(0, stride * image.height(), stride)
    ):
        raise RuntimeError(f"Sheet {index + 1} preview contains no visible drawing.")


def _check_pdf(path: Path, expected_pages: int) -> None:
    with path.open("rb") as file:
        document = PdfReader(file)
        if len(document.pages) != expected_pages:
            raise RuntimeError(f'"{path.name}" should contain {expected_pages} PDF pages.')
        for page in document.pages:
            contents = page.get_contents()
            if contents is None or not contents.get_data().strip():
                raise RuntimeError(f'"{path.name}" contains an empty PDF page.')


def run(app: QApplication, window: MainWindow, source: Path, output: Path) -> int:
    """Import, preview and export through the running application's normal workflow."""
    output.mkdir(parents=True, exist_ok=True)
    errors = []
    sheets = []
    try:
        if not window.isVisible():
            raise RuntimeError("The Plotset window did not open.")
        _import_drawing(app, window, source)
        sheets = window.sheets()
        if not sheets:
            raise RuntimeError(f'The import did not create sheets from "{source.name}".')
        for index in range(len(sheets)):
            _check_preview(window, index)
        book = output / "book.pdf"
        write_book(sheets, book)
        _check_pdf(book, len(sheets))
        folder = output / "sheets"
        folder.mkdir(exist_ok=True)
        exports = write_separate(sheets, folder)
        if len(set(exports)) != len(sheets):
            raise RuntimeError("Separate export did not create a PDF for each sheet.")
        for pdf in exports:
            _check_pdf(pdf, 1)
    except Exception:
        errors.append(traceback.format_exc())

    try:
        if window.job is not None:
            window.job.wait(5000)
            app.processEvents()
        window.dirty = False
        if not window.close():
            raise RuntimeError("The Plotset window did not close after the smoke test.")
    except Exception:
        errors.append(traceback.format_exc())

    result = output / "smoke-result.txt"
    if errors:
        result.write_text("FAIL\n" + "\n".join(errors), encoding="utf-8")
        return 1
    result.write_text(f"PASS\nImported, previewed and exported {len(sheets)} sheet(s).\n", encoding="utf-8")
    return 0
