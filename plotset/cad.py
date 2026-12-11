"""Local CAD conversion backends used by the sheet organizer."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile, mkdtemp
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


def _render_dxf(drawing: Drawing, layout: Layout, output: Path, monochrome: bool) -> None:
    import numpy as np
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.layout import Margins, Page
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from matplotlib.backends.backend_pdf import FigureCanvasPdf
    from matplotlib.figure import Figure
    from PIL import Image

    class PlotFrontend(Frontend):
        def draw_simple_mtext(self, mtext, properties):
            # ezdxf's simple text renderer does not draw background masks.
            if mtext.dxf.get("bg_fill", 0):
                self.draw_complex_mtext(mtext, properties)
            else:
                super().draw_simple_mtext(mtext, properties)

    class PlotBackend(MatplotlibBackend):
        def draw_filled_polygon(self, points, properties):
            # ezdxf's BLACK policy also recolors wipeout and text-mask fills.
            # Restore those fills to paper white without recoloring the text.
            entity = self.current_entity
            if monochrome and entity is not None and entity.dxftype() in {
                "WIPEOUT", "MTEXT", "ATTRIB", "ATTDEF"
            }:
                properties = properties._replace(color="#ffffff")
            super().draw_filled_polygon(points, properties)

        def draw_image(self, image_data, properties):
            if monochrome:
                pixels = image_data.image
                gray = np.asarray(Image.fromarray(pixels).convert("L"))
                pixels[:, :, :3] = gray[:, :, None]
            super().draw_image(image_data, properties)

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
        config = Configuration(
            background_policy=BackgroundPolicy.WHITE,
            color_policy=ColorPolicy.BLACK if monochrome else ColorPolicy.COLOR,
        )
        try:
            backend = PlotBackend(axes, adjust_figure=False)
            PlotFrontend(RenderContext(drawing), backend, config=config).draw_layout(layout)
            if not axes.has_data():
                raise ValueError("The layout has no geometry this converter can draw.")
            FigureCanvasPdf(figure).print_pdf(output)
        finally:
            figure.clear()
    _verify_pdf(output, (inches[0] * _POINTS_PER_INCH, inches[1] * _POINTS_PER_INCH))


def convert_dxf(
    source: Path, directory: Path, layouts: list[str] | None = None, *, monochrome: bool = True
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
                _render_dxf(drawing, layout, output, monochrome)
            except Exception as error:
                raise RuntimeError(f'Could not render layout "{layout.name}": {error}') from error
            results.append((layout.name, output))
    return results


def _portable_dwg2dxf() -> Path | None:
    if os.name != "nt":
        return None
    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).parent / "LibreDWG" / "dwg2dxf.exe"
        if bundled.is_file():
            return bundled
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data and Path(local_app_data).is_absolute():
        converter = Path(local_app_data) / "Plotset" / "LibreDWG" / "dwg2dxf.exe"
        if converter.is_file():
            return converter
    return None


def _find_libredwg() -> str | None:
    portable = _portable_dwg2dxf()
    return str(portable) if portable else shutil.which("dwg2dxf")


def _run_dwg_converter(
    argv: list[str], source: Path, output: Path, name: str, hint: str = ""
) -> None:
    if os.name == "nt" and Path(argv[0]).suffix.lower() in {".bat", ".cmd"}:
        raise ValueError("Select the converter executable directly to convert DWG files.")
    environment = os.environ.copy()
    if sys.platform.startswith("linux"):
        if name == "LibreCAD":
            environment.setdefault("QT_QPA_PLATFORM", "offscreen")
        if getattr(sys, "frozen", False):
            # External converters need their own libraries in a bundled app.
            original_library_path = environment.get("LD_LIBRARY_PATH_ORIG")
            if original_library_path is None:
                environment.pop("LD_LIBRARY_PATH", None)
            else:
                environment["LD_LIBRARY_PATH"] = original_library_path

    with TemporaryFile() as log:
        try:
            result = subprocess.run(
                argv,
                cwd=output.parent,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=_DWG_TIMEOUT_SECONDS,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f'{name} did not finish converting "{source.name}" within two minutes.'
            ) from error
        except OSError as error:
            raise OSError(f"Could not start {name}: {error}") from error
        if result.returncode != 0 or not output.is_file():
            end = log.seek(0, os.SEEK_END)
            log.seek(max(0, end - 1024))
            detail = log.read().decode("utf-8", errors="replace").strip()
            message = f'{name} could not convert "{source.name}".'
            if hint:
                message = f"{message} {hint}"
            if detail:
                message = f"{message}\n{detail}"
            raise RuntimeError(message)


def _convert_dwg_via_dxf(
    source: Path, directory: Path, command: list[str], converter: str, monochrome: bool
) -> list[tuple[str, Path]]:
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="dwg-", dir=directory) as temporary:
        intermediate = Path(temporary).resolve() / "drawing.dxf"
        # LibreDWG can report recoverable warnings on stderr with a successful exit.
        _run_dwg_converter(
            [*command, "-o", str(intermediate), str(source)], source, intermediate, converter
        )
        try:
            sheets = convert_dxf(intermediate, directory, monochrome=monochrome)
        except (ValueError, OSError, RuntimeError) as error:
            raise RuntimeError(f'Could not render the DXF from "{source.name}": {error}') from error
    return [(source.stem if name == "Model" else name, pdf) for name, pdf in sheets]


def convert_dwg(
    source: Path, directory: Path, executable: str | None = None, *, monochrome: bool = True
) -> list[tuple[str, Path]]:
    """Convert a DWG locally using LibreCAD or LibreDWG and the DXF renderer."""
    source = _source_file(source)
    if executable:
        command = shutil.which(os.path.expanduser(executable))
        if not command:
            raise ValueError(
                "Could not find the selected DWG converter. Select an installed converter "
                "or clear the selection to use automatic discovery."
            )
    else:
        command = _find_libredwg() or shutil.which("librecad")
        if not command:
            hint = (
                r" Extract the official LibreDWG Windows ZIP into %LOCALAPPDATA%\Plotset\LibreDWG"
                r" so dwg2dxf.exe and its DLLs sit in that folder."
                if os.name == "nt" else ""
            )
            raise ValueError(
                "No DWG converter was found. Select a DWG-enabled LibreCAD or LibreDWG executable."
                + hint
            )

    command = os.path.abspath(command)
    if Path(command).name.lower() in {"dwg2dxf", "dwg2dxf.exe"}:
        return _convert_dwg_via_dxf(source, directory, [command], "LibreDWG", monochrome)

    # LibreCAD's direct PDF monochrome flag can leave colored entities. Using its
    # DXF export for both styles gives matching geometry and layouts.
    try:
        return _convert_dwg_via_dxf(
            source, directory, [command, "dwg2dxf", "-V", "r2018"], "LibreCAD", monochrome
        )
    except (RuntimeError, OSError) as dxf_error:
        if monochrome:
            fallback = _find_libredwg()
            if fallback:
                try:
                    return _convert_dwg_via_dxf(
                        source, directory, [os.path.abspath(fallback)], "LibreDWG", monochrome
                    )
                except (RuntimeError, OSError) as fallback_error:
                    raise RuntimeError(f"{dxf_error}\n{fallback_error}") from fallback_error
            raise RuntimeError(
                f"{dxf_error}\nBlack-and-white plotting requires a LibreCAD build "
                "with a working dwg2dxf command or a LibreDWG converter."
            ) from dxf_error

        # Older custom builds can still plot original drawing colors directly.
        try:
            with _conversion_directory(directory) as work:
                output = work / "sheet-001.pdf"
                _run_dwg_converter(
                    [command, "dwg2pdf", "-a", "-z", "1x1", "-o", str(output), str(source)],
                    source,
                    output,
                    "LibreCAD",
                    "Check that this build supports the dwg2pdf command.",
                )
                _verify_pdf(output)
        except (RuntimeError, OSError) as pdf_error:
            raise RuntimeError(f"DXF conversion: {dxf_error}\nPDF conversion: {pdf_error}") from pdf_error
    return [(source.stem, output)]
