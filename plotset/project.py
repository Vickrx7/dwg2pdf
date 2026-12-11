"""Persist an ordered sheet set with its rendered PDFs in a local archive."""

import json
import os
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from .documents import Sheet, pdf_sheets


MANIFEST_NAME = "manifest.json"
FORMAT_VERSION = 1


def save_project(sheets: Sequence[Sheet], destination: Path) -> None:
    """Replace the destination with a self-contained project after writing it."""
    documents: dict[Path, int] = {}
    records = []
    for sheet in sheets:
        document = documents.setdefault(sheet.pdf.resolve(), len(documents))
        records.append({
            "source": sheet.source.as_posix(),
            "document": document,
            "title": sheet.title,
            "page": sheet.page,
        })

    if destination.resolve() in documents:
        raise ValueError("Choose a project file instead of replacing a sheet PDF.")

    manifest = {"version": FORMAT_VERSION, "sheets": records}
    temporary = NamedTemporaryFile(suffix=".tmp", dir=destination.parent, delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary, ZipFile(temporary, "w") as archive:
            archive.writestr(MANIFEST_NAME, json.dumps(manifest))
            for pdf, document in documents.items():
                archive.write(pdf, f"documents/{document}.pdf")
        os.replace(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def _member(members: dict[str, ZipInfo], name: str) -> ZipInfo:
    info = members.get(name)
    if info is None or info.is_dir():
        raise ValueError("The project is missing a required file.")
    if info.compress_type != ZIP_STORED or info.flag_bits & 1:
        raise ValueError("The project contains an unsupported archive entry.")
    return info


def _read_sheets(archive: ZipFile, directory: Path) -> list[Sheet]:
    members = {info.filename: info for info in archive.infolist()}
    if len(members) != len(archive.infolist()):
        raise ValueError("The project contains duplicate archive entries.")

    manifest = json.loads(archive.read(_member(members, MANIFEST_NAME)).decode("utf-8"))
    if not isinstance(manifest, dict) or type(manifest.get("version")) is not int:
        raise ValueError("The project manifest is invalid.")
    if manifest["version"] != FORMAT_VERSION:
        raise ValueError("This version of Plotset cannot open the project format.")
    records = manifest.get("sheets")
    if not isinstance(records, list):
        raise ValueError("The project sheet list is invalid.")

    documents: dict[int, list[Sheet]] = {}
    sheets = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("A sheet in the project has invalid metadata.")
        source, title = record.get("source"), record.get("title")
        document, page = record.get("document"), record.get("page")
        if (
            not isinstance(source, str) or not source or "\x00" in source
            or not isinstance(title, str) or not title.strip()
            or type(document) is not int or not 0 <= document < len(records)
            or type(page) is not int or page < 0
        ):
            raise ValueError("A sheet in the project has invalid metadata.")

        if document not in documents:
            entry = _member(members, f"documents/{document}.pdf")
            pdf = directory / f"{document}.pdf"
            with archive.open(entry) as source_pdf, pdf.open("xb") as target_pdf:
                shutil.copyfileobj(source_pdf, target_pdf)
            documents[document] = pdf_sheets(pdf, pdf)

        pages = documents[document]
        if page >= len(pages):
            raise ValueError("A sheet refers to a PDF page missing from the project.")
        sheets.append(replace(pages[page], source=Path(source), title=title))

    return sheets


def open_project(source: Path, directory: Path) -> list[Sheet]:
    """Open a project into a private folder, leaving other cached files intact."""
    cache = Path(mkdtemp(prefix="project-", dir=directory))
    try:
        with ZipFile(source) as archive:
            return _read_sheets(archive, cache)
    except (BadZipFile, EOFError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        shutil.rmtree(cache, ignore_errors=True)
        raise ValueError("The Plotset project is damaged or could not be read.") from error
    except BaseException:
        shutil.rmtree(cache, ignore_errors=True)
        raise
