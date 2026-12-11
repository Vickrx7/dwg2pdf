"""Render CAD sheets and replace their plotted pages in an existing set."""

import shutil
from collections import defaultdict
from pathlib import Path
from tempfile import mkdtemp

from .cad import convert_dwg, convert_dxf
from .documents import Sheet, pdf_sheets


CAD_SUFFIXES = {".dwg", ".dxf"}


def render_cad_sheets(
    source: Path, directory: Path, converter: str | None, monochrome: bool
) -> list[Sheet]:
    """Render one drawing and name its sheets consistently with saved sets."""
    suffix = source.suffix.lower()
    if suffix == ".dwg":
        plots = convert_dwg(source, directory, converter, monochrome=monochrome)
    elif suffix == ".dxf":
        plots = convert_dxf(source, directory, monochrome=monochrome)
    else:
        raise ValueError(f'"{source.name}" is not a DWG or DXF drawing.')

    sheets = []
    for layout, pdf in plots:
        title = source.stem if suffix == ".dxf" and layout == "Model" else layout
        sheets.extend(pdf_sheets(source, pdf, title))
    return sheets


def replot_sheets(
    sheets: list[Sheet], directory: Path, converter: str | None, monochrome: bool
) -> list[Sheet]:
    """Build an updated set without changing its original cached pages."""
    sources = dict.fromkeys(
        sheet.source for sheet in sheets if sheet.source.suffix.lower() in CAD_SUFFIXES
    )
    if not sources:
        return list(sheets)

    for source in sources:
        if not source.expanduser().is_file():
            raise ValueError(f'Could not find the original CAD drawing "{source.name}" at {source}.')

    directory.mkdir(parents=True, exist_ok=True)
    staging = Path(mkdtemp(prefix="replot-", dir=directory))
    try:
        replacements: dict[tuple[Path, str, int], list[Sheet]] = defaultdict(list)
        for source in sources:
            try:
                rendered = render_cad_sheets(source, staging, converter, monochrome)
            except (ValueError, RuntimeError, OSError) as error:
                raise RuntimeError(f'Could not replot "{source.name}": {error}') from error
            for sheet in rendered:
                replacements[sheet.source, sheet.title, sheet.page].append(sheet)

        updated = []
        for sheet in sheets:
            if sheet.source.suffix.lower() not in CAD_SUFFIXES:
                updated.append(sheet)
                continue
            matches = replacements.get((sheet.source, sheet.title, sheet.page), [])
            if not matches:
                raise ValueError(f'Could not find sheet "{sheet.title}" in "{sheet.source.name}".')
            if len(matches) > 1:
                raise ValueError(f'Sheet "{sheet.title}" is ambiguous in "{sheet.source.name}".')
            updated.append(matches[0])
        return updated
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
