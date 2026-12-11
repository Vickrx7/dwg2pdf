"""Local CAD conversion backends used by the sheet organizer."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkdtemp
from threading import Lock
from typing import TYPE_CHECKING, Iterator

if TYPE_CHECKING:
    from ezdxf.document import Drawing
    from ezdxf.layouts import Layout


_MM_PER_INCH = 25.4
_POINTS_PER_INCH = 72
_DWG_TIMEOUT_SECONDS = 120
_DXF_RENDER_LOCK = Lock()


def _source_file(source: Path) -> Path:
    source = source.expanduser().resolve()
    if not source.is_file():
        raise ValueError(f'Could not find the drawing "{source.name}".')
    return source


def _read_dxf(source: Path) -> Drawing:
    import ezdxf

    source = _source_file(source)
    try:
        return ezdxf.readfile(source)
    except (ezdxf.DXFError, ValueError) as error:
        raise ValueError(
            f'Could not read "{source.name}" as a DXF drawing: {error}'
        ) from error


def _available_layouts(drawing: Drawing) -> list[str]:
    paperspace = []
    for name in drawing.layouts.names_in_taborder():
        layout = drawing.layouts.get(name)
        if layout.is_modelspace:
            continue
        # The overall paperspace viewport is present even in an empty tab.
        if any(
            entity.dxftype() != "VIEWPORT" or (entity.dxf.id > 1 and entity.dxf.status > 0)
            for entity in layout
        ):
            paperspace.append(name)
    return paperspace or [drawing.modelspace().name]


def dxf_layouts(source: Path) -> list[str]:
    """Return populated paperspace tabs in drawing order, or Model."""
    return _available_layouts(_read_dxf(source))


@contextmanager
def _conversion_directory(directory: Path) -> Iterator[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(prefix="cad-", dir=directory)).resolve()
    try:
        yield work
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _verify_pdf(
    output: Path, expected_size: tuple[float, float] | None = None
) -> None:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        with output.open("rb") as file:
            reader = PdfReader(file)
            if len(reader.pages) != 1:
                raise RuntimeError("The converter did not produce a single PDF sheet.")
            page = reader.pages[0]
            actual_size = float(page.mediabox.width), float(page.mediabox.height)
            if not all(math.isfinite(value) and value > 0 for value in actual_size):
                raise RuntimeError("The converter returned an invalid PDF page size.")
            if expected_size and any(
                abs(actual - expected) > 0.1
                for actual, expected in zip(actual_size, expected_size)
            ):
                raise RuntimeError("The rendered PDF page size differs from the selected paper size.")
            contents = page.get_contents()
            if contents is None or not contents.get_data().strip():
                raise RuntimeError("The converter produced an empty PDF sheet.")
    except (OSError, PdfReadError, ValueError) as error:
        raise RuntimeError("The converter did not produce a readable PDF.") from error


def _render_dxf(drawing: Drawing, layout: Layout, output: Path) -> None:
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.layout import Margins, Page
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.addons.drawing.properties import LayoutProperties
    from matplotlib.backends.backend_pdf import FigureCanvasPdf
    from matplotlib.figure import Figure

    # Use the layout's paper dimensions, including its stored page orientation.
    # Model space and layouts with unusable page settings use A3 landscape.
    page = Page.from_dxf_layout(layout.dxf_layout)
    width, height = page.width_in_mm, page.height_in_mm
    margins = page.margins
    if layout.is_modelspace or not all(
        math.isfinite(value) and value > 0 for value in (width, height)
    ):
        width, height = 420.0, 297.0
        margins = Margins.all(10.0)
    top, right, bottom, left = margins
    if (
        not all(math.isfinite(value) and value >= 0 for value in margins)
        or left + right >= width
        or top + bottom >= height
    ):
        top = right = bottom = left = min(width, height) * 0.025

    inches = width / _MM_PER_INCH, height / _MM_PER_INCH
    with _DXF_RENDER_LOCK:
        figure = Figure(figsize=inches, facecolor="white")
        plot_area = [
            left / width,
            bottom / height,
            (width - left - right) / width,
            (height - top - bottom) / height,
        ]
        axes = figure.add_axes(plot_area)
        layout_colors = LayoutProperties.from_layout(layout)
        layout_colors.set_colors("#ffffff")
        try:
            backend = MatplotlibBackend(axes, adjust_figure=False)
            Frontend(RenderContext(drawing), backend).draw_layout(
                layout, layout_properties=layout_colors
            )
            if not axes.has_data():
                raise ValueError("The layout has no geometry this converter can draw.")
            FigureCanvasPdf(figure).print_pdf(output)
        finally:
            figure.clear()
    _verify_pdf(output, (inches[0] * _POINTS_PER_INCH, inches[1] * _POINTS_PER_INCH))


def convert_dxf(
    source: Path, directory: Path, layouts: list[str] | None = None
) -> list[tuple[str, Path]]:
    """Fit each selected DXF layout onto its own vector PDF sheet."""
    drawing = _read_dxf(source)
    layout_names = _available_layouts(drawing) if layouts is None else layouts
    if not layout_names:
        raise ValueError("Choose at least one DXF layout to convert.")
    selected = []
    for layout_name in layout_names:
        if not layout_name.strip():
            raise ValueError("Choose a named DXF layout.")
        try:
            selected.append(drawing.layouts.get(layout_name))
        except KeyError as error:
            raise ValueError(f'Layout "{layout_name}" is no longer in "{source.name}".') from error

    results = []
    with _conversion_directory(directory) as work:
        for index, layout in enumerate(selected, start=1):
            output = work / f"sheet-{index:03d}.pdf"
            try:
                _render_dxf(drawing, layout, output)
            except Exception as error:
                raise RuntimeError(f'Could not render layout "{layout.name}": {error}') from error
            results.append((layout.name, output))
    return results


def convert_dwg(
    source: Path, directory: Path, executable: str | None = None
) -> list[tuple[str, Path]]:
    """Use an installed DWG-enabled LibreCAD to fit one drawing onto one sheet."""
    source = _source_file(source)
    command = shutil.which(os.path.expanduser(executable) if executable else "librecad")
    if not command:
        raise ValueError(
            "Could not find LibreCAD. Select the executable for a build with the dwg2pdf command."
        )
    command = os.path.abspath(command)
    if os.name == "nt" and Path(command).suffix.lower() in {".bat", ".cmd"}:
        raise ValueError("Select LibreCAD.exe directly to convert DWG files.")
    environment = os.environ.copy()
    if sys.platform.startswith("linux"):
        environment.setdefault("QT_QPA_PLATFORM", "offscreen")
        if getattr(sys, "frozen", False):
            # A bundled app's private Qt libraries must stay out of LibreCAD.
            original_library_path = environment.get("LD_LIBRARY_PATH_ORIG")
            if original_library_path is None:
                environment.pop("LD_LIBRARY_PATH", None)
            else:
                environment["LD_LIBRARY_PATH"] = original_library_path

    with _conversion_directory(directory) as work:
        output = work / "sheet-001.pdf"
        try:
            result = subprocess.run(
                [command, "dwg2pdf", "-a", "-z", "1x1", "-o", str(output), str(source)],
                cwd=work,
                env=environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=_DWG_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f'LibreCAD did not finish converting "{source.name}" within two minutes.'
            ) from error
        except OSError as error:
            raise OSError(f"Could not start LibreCAD: {error}") from error
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr.strip() or result.stdout.strip())[-700:]
            message = (
                f'LibreCAD could not convert "{source.name}". '
                "Check that this build supports the dwg2pdf command."
            )
            if detail:
                message = f"{message}\n{detail}"
            raise RuntimeError(message)
        _verify_pdf(output)
    return [(source.stem, output)]
