"""Inspect PDF sheets and export them in the order selected by the user."""

from __future__ import annotations

import errno
import math
import os
import re
import shutil
import unicodedata
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError, FileNotDecryptedError, PyPdfError


class DocumentError(ValueError):
    """The selected document or export destination cannot be used."""


@dataclass(frozen=True)
class Sheet:
    source: Path
    pdf: Path
    title: str
    page: int
    width: float
    height: float


_INVALID_FILENAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_FILENAME = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]")
_INVALID_PDF = (PyPdfError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError)
_NO_HARD_LINKS = {errno.EPERM, errno.EXDEV, errno.EMLINK, errno.ENOSYS, errno.ENOTSUP}


def _open_pdf(resources: ExitStack, path: Path, label: str) -> PdfReader:
    locked = f'"{label}" is password-protected. Import an unlocked copy.'
    try:
        stream = resources.enter_context(path.open("rb"))
        reader = PdfReader(stream)
    except OSError as error:
        raise DocumentError(f'Could not open "{label}" ({error.strerror or error}).') from error
    except (DependencyError, FileNotDecryptedError) as error:
        raise DocumentError(locked) from error
    except _INVALID_PDF as error:
        raise DocumentError(f'"{label}" is damaged or is not a readable PDF.') from error

    if reader.is_encrypted:
        raise DocumentError(locked)
    return reader


def pdf_sheets(source: Path, pdf: Path, title: str | None = None) -> list[Sheet]:
    """Describe each PDF page using its visible size in PDF points."""
    name = (title or "").strip() or source.stem or "Sheet"
    with ExitStack() as resources:
        reader = _open_pdf(resources, pdf, source.name)
        sheets = []
        try:
            page_count = len(reader.pages)
            for index, page in enumerate(reader.pages):
                width = float(page.cropbox.width) * float(page.user_unit)
                height = float(page.cropbox.height) * float(page.user_unit)
                if page.rotation % 180 == 90:
                    width, height = height, width
                if not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
                    raise ValueError("Invalid page dimensions")
                page_title = name if page_count == 1 else f"{name} — Page {index + 1}"
                sheets.append(Sheet(source, pdf, page_title, index, width, height))
        except _INVALID_PDF as error:
            raise DocumentError(f'"{source.name}" contains an unreadable PDF page.') from error

    if not sheets:
        raise DocumentError(f'"{source.name}" has no PDF pages.')
    return sheets


def _add_sheet(writer: PdfWriter, reader: PdfReader, sheet: Sheet) -> None:
    try:
        if sheet.page < 0:
            raise IndexError("Invalid page number")
        writer.add_page(reader.pages[sheet.page])
    except _INVALID_PDF as error:
        raise DocumentError(f'Could not export "{sheet.title}". Try importing that file again.') from error


def _write_pdf(writer: PdfWriter, staged: Path) -> None:
    with staged.open("wb") as output:
        try:
            writer.write(output)
        except _INVALID_PDF as error:
            raise DocumentError("Could not write the PDF. Try importing the sheets again.") from error


def _publish_pdf(staged: Path, destination: Path) -> None:
    # A hard link publishes a complete file without replacing an existing path.
    try:
        os.link(staged, destination)
    except OSError as error:
        if error.errno not in _NO_HARD_LINKS:
            raise
    else:
        return

    # Filesystems without hard links still need an exclusive destination.
    with staged.open("rb") as source:
        identity = None
        try:
            with destination.open("xb") as output:
                identity = os.fstat(output.fileno())
                shutil.copyfileobj(source, output)
        except BaseException:
            try:
                if identity is not None and os.path.samestat(identity, destination.stat(follow_symlinks=False)):
                    destination.unlink()
            except OSError:
                pass
            raise


def write_book(sheets: Sequence[Sheet], destination: Path) -> None:
    """Write one vector PDF in sheet order, preserving existing files."""
    if not sheets:
        raise DocumentError("Add at least one sheet before exporting.")
    if os.path.lexists(destination):
        raise DocumentError(f'"{destination.name}" already exists. Choose a different name.')

    with TemporaryDirectory(prefix=".plotset-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "book.pdf"
        with ExitStack() as resources:
            writer = PdfWriter()
            readers: dict[Path, PdfReader] = {}
            for sheet in sheets:
                if sheet.pdf not in readers:
                    readers[sheet.pdf] = _open_pdf(resources, sheet.pdf, sheet.source.name)
                _add_sheet(writer, readers[sheet.pdf], sheet)
            _write_pdf(writer, staged)

        try:
            _publish_pdf(staged, destination)
        except FileExistsError as error:
            raise DocumentError(f'"{destination.name}" already exists. Choose a different name.') from error


def _filename_stem(title: str) -> str:
    clean = _INVALID_FILENAME_CHARACTERS.sub("_", title).strip()
    encoded = clean.encode("utf-8", errors="ignore")[:160]
    stem = encoded.decode("utf-8", errors="ignore").rstrip(". ") or "Sheet"
    if _RESERVED_FILENAME.fullmatch(stem.partition(".")[0].rstrip().upper()):
        stem = f"_{stem}"
    return stem


def _filename_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _publish_sheet(staged: Path, folder: Path, stem: str, used: set[str]) -> Path:
    index = 1
    while True:
        name = f"{stem}.pdf" if index == 1 else f"{stem} ({index}).pdf"
        key = _filename_key(name)
        if key not in used:
            destination = folder / name
            try:
                _publish_pdf(staged, destination)
            except FileExistsError:
                pass
            else:
                used.add(key)
                return destination
        index += 1


def write_separate(sheets: Sequence[Sheet], destination: Path) -> list[Path]:
    """Write one PDF per sheet and return the output paths in sheet order."""
    if not sheets:
        raise DocumentError("Add at least one sheet before exporting.")

    with TemporaryDirectory(prefix=".plotset-", dir=destination) as temporary:
        staged = []
        with ExitStack() as resources:
            readers: dict[Path, PdfReader] = {}
            for index, sheet in enumerate(sheets):
                if sheet.pdf not in readers:
                    readers[sheet.pdf] = _open_pdf(resources, sheet.pdf, sheet.source.name)
                writer = PdfWriter()
                _add_sheet(writer, readers[sheet.pdf], sheet)
                path = Path(temporary) / f"{index}.pdf"
                _write_pdf(writer, path)
                staged.append((path, _filename_stem(sheet.title)))

        outputs = []
        used = {_filename_key(path.name) for path in destination.iterdir()}
        for path, stem in staged:
            try:
                outputs.append(_publish_sheet(path, destination, stem, used))
            except OSError as error:
                if not outputs:
                    raise
                raise DocumentError(
                    f"Writing a file failed after exporting {len(outputs)} of {len(sheets)} sheets to {destination} "
                    f"({error.strerror or error})."
                ) from error

    return outputs
