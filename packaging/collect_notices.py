"""Stage notices and source references for a frozen Plotset desktop bundle."""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import tomllib
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path
from urllib.request import urlopen

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from PySide6.QtCore import qVersion


GITHUB_RAW = "https://raw.githubusercontent.com"
LICENSE_NAME = re.compile(r"^(?:authors|copying|copyright|licen[cs]e|notices?)(?:[._-]|$)", re.IGNORECASE)
QT_LICENSE_FILES = ("LGPL-3.0-only.txt", "GPL-3.0-only.txt", "GPL-2.0-only.txt")
QT_DISTRIBUTIONS = {"pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf", "shiboken6"}
# Qt PDF is released separately. This source revision updates its product
# dependencies to the Qt Base version used by the pinned PySide6 wheels.
QT_PDF_SOURCES = {
    "6.12.1.140": ("6.140.0", "3a2e0225bb1a65795dcbd4b150279085d19d956a", "5c3c0d0eb9b81f1cfb82513c8fde9905fb2cf4fe"),
}
PDFIUM_LICENSE_FILES = {
    "Chromium.txt": "LICENSE",
    "PDFium.txt": "third_party/pdfium/LICENSE",
    "Anti-Grain-Geometry.txt": "third_party/pdfium/third_party/agg23/copying",
    "BigInt.txt": "third_party/pdfium/third_party/bigint/LICENSE",
    "FreeType.txt": "third_party/freetype/src/docs/FTL.TXT",
    "HarfBuzz.txt": "third_party/harfbuzz-ng/src/COPYING",
    "libjpeg-turbo.md": "third_party/libjpeg_turbo/LICENSE.md",
    "libjpeg-turbo-IJG.txt": "third_party/libjpeg_turbo/README.ijg",
    "libpng.txt": "third_party/libpng/LICENSE",
    "LibTIFF.md": "third_party/pdfium/third_party/libtiff/LICENSE.md",
    "LittleCMS.txt": "third_party/pdfium/third_party/lcms/LICENSE",
    "NotoSansCJK.txt": "third_party/pdfium/third_party/NotoSansCJK/LICENSE",
    "OpenJPEG.txt": "third_party/pdfium/third_party/libopenjpeg/LICENSE",
    "zlib.txt": "third_party/zlib/LICENSE",
}


def runtime_distributions(include_webengine: bool) -> list[metadata.Distribution]:
    """Follow the app's installed runtime requirements, excluding build tools."""
    pending = ["plotset"]
    visited: dict[str, metadata.Distribution] = {}
    while pending:
        name = canonicalize_name(pending.pop())
        if name in visited or (name == "pyside6-webengine" and not include_webengine):
            continue
        distribution = metadata.distribution(name)
        visited[name] = distribution
        for declaration in distribution.requires or []:
            requirement = Requirement(declaration)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                pending.append(requirement.name)

    del visited["plotset"]
    # The bootloader is part of the executable. Its build dependencies are not.
    visited["pyinstaller"] = metadata.distribution("pyinstaller")
    return [visited[name] for name in sorted(visited)]


def copy_distribution_notices(distribution: metadata.Distribution, destination: Path) -> int:
    declared = set(distribution.metadata.get_all("License-File", []))
    count = 0
    for entry in distribution.files or []:
        # Preserve paths so packages with several upstream LICENSE files keep them all.
        if ".." in entry.parts or entry.is_absolute():
            continue
        name = entry.as_posix()
        if not LICENSE_NAME.match(entry.name) and not any(name.endswith("/" + path) for path in declared):
            continue
        source = Path(distribution.locate_file(entry))
        if source.is_file():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            count += 1
    return count


def upstream_text(url: str, path: Path) -> None:
    with urlopen(url, timeout=30) as response:
        data = response.read()
    if not data.strip():
        raise ValueError(f"Empty notice at {url}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def copy_python_notices(destination: Path) -> list[str]:
    version = ".".join(str(number) for number in sys.version_info[:3])
    destination.mkdir(parents=True, exist_ok=True)
    license_file = Path(sys.base_prefix) / "LICENSE.txt"
    if license_file.is_file():
        shutil.copyfile(license_file, destination / "LICENSE.txt")
    else:
        upstream_text(f"{GITHUB_RAW}/python/cpython/v{version}/LICENSE", destination / "LICENSE.txt")
    return [
        f"CPython {version} (Python Software Foundation License)",
        f"  Source: https://github.com/python/cpython/tree/v{version}",
        f"  Release: https://www.python.org/downloads/release/python-{version.replace('.', '')}/",
    ]


def copy_qt_notices(destination: Path) -> list[str]:
    qt_version = qVersion()
    binding_version = metadata.version("pyside6")
    pdf_wheel_version = metadata.version("pyside6-pdf")
    try:
        pdf_version, qt_pdf_revision, chromium_revision = QT_PDF_SOURCES[pdf_wheel_version]
    except KeyError as error:
        raise ValueError(f"Update the Qt PDF source references for PySide6_Pdf {pdf_wheel_version}.") from error

    for name in QT_LICENSE_FILES:
        upstream_text(f"{GITHUB_RAW}/qt/qtbase/v{qt_version}/LICENSES/{name}", destination / name)
    pdf_notices = destination / "pdfium"
    for name, path in PDFIUM_LICENSE_FILES.items():
        upstream_text(
            f"{GITHUB_RAW}/qt/qtwebengine-chromium/{chromium_revision}/chromium/{path}", pdf_notices / name,
        )
    upstream_text(
        f"{GITHUB_RAW}/qt/qtwebengine/{qt_pdf_revision}/LICENSE.md", destination / "QtPdf-Licensing.md",
    )

    return [
        f"Qt {qt_version} and PySide6 {binding_version}",
        f"  Qt release sources: https://download.qt.io/archive/qt/{qt_version.rsplit('.', 1)[0]}/{qt_version}/single/",
        f"  Qt Base source: https://github.com/qt/qtbase/tree/v{qt_version}",
        f"  Qt for Python source: https://github.com/qtproject/pyside-pyside-setup/tree/v{binding_version}",
        "  Qt attributions: https://doc.qt.io/qt-6/licenses-used-in-qt.html",
        "  Qt license texts: licenses/runtime/qt/",
        "",
        f"Qt PDF {pdf_version} (PySide6_Pdf {pdf_wheel_version})",
        f"  Qt PDF release source: https://github.com/qt/qtwebengine/tree/v{pdf_version}",
        "  Public maintenance source using the bundled Qt Base release:",
        f"    https://github.com/qt/qtwebengine/tree/{qt_pdf_revision}",
        "  Chromium/PDFium source pinned in that maintenance revision:",
        f"    https://github.com/qt/qtwebengine-chromium/tree/{chromium_revision}",
        "  Qt PDF attributions: https://doc.qt.io/qt-6/qtpdf-licensing.html",
        "  PDFium and third-party license texts: licenses/runtime/qt/pdfium/",
    ]


def project_links(distribution: metadata.Distribution) -> Iterable[str]:
    for value in distribution.metadata.get_all("Project-URL", []):
        label, comma, url = value.partition(",")
        if comma and label.strip().casefold() in {"source", "source code", "repository", "github"}:
            yield url.strip()


def distribution_notice(distribution: metadata.Distribution, licenses: Path) -> list[str]:
    name = distribution.metadata["Name"]
    version = distribution.version
    normalized = canonicalize_name(name)
    expression = distribution.metadata.get("License-Expression")
    license_path = licenses / f"{normalized}-{version}"
    count = copy_distribution_notices(distribution, license_path)
    if not count and normalized not in QT_DISTRIBUTIONS:
        raise ValueError(f"No packaged license files found for {name} {version}")

    lines = [f"{name} {version}" + (f" ({expression})" if expression else "")]
    lines.extend(f"  Source repository: {url}" for url in dict.fromkeys(project_links(distribution)))
    lines.append(f"  Release and source downloads: https://pypi.org/project/{name}/{version}/#files")
    if count:
        lines.append(f"  Packaged license files: licenses/runtime/{license_path.name}/")
    return lines


def copy_project_source(project: Path, destination: Path) -> str:
    manifest = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        project / "plotset", destination / "plotset",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True,
    )
    for name in ("pyproject.toml", "README.md", "LICENSE", "LICENSE.txt", "NOTICE", "NOTICE.txt"):
        source = project / name
        if source.is_file():
            shutil.copyfile(source, destination / name)
    return manifest["project"]["version"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle_root", type=Path, help="PyInstaller onedir bundle root")
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    bundle = args.bundle_root.resolve()
    if not (bundle / "_internal").is_dir():
        parser.error("bundle_root must contain the PyInstaller _internal directory")

    licenses = bundle / "licenses" / "runtime"
    licenses.mkdir(parents=True, exist_ok=True)
    with_webengine = any("qt6webenginecore" in path.name.lower() for path in (bundle / "_internal").rglob("*"))
    components = [copy_python_notices(licenses / "cpython")]
    components.extend(distribution_notice(dist, licenses) for dist in runtime_distributions(with_webengine))
    components.append(copy_qt_notices(licenses / "qt"))
    version = copy_project_source(args.project_root, bundle / "source" / "Plotset")

    header = [
        f"Third-party notices for Plotset {version}",
        "",
        "License texts are in licenses/runtime. Plotset's application source is in source/Plotset.",
        "Qt and PySide6 are separate shared libraries in _internal/PySide6. Their source references",
        "are listed below so recipients can build and substitute compatible versions of the libraries.",
        "",
    ]
    text = "\n".join(header + ["\n".join(component) + "\n" for component in components])
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text(text, encoding="utf-8")
    print(f"Staged Plotset source and runtime notices for {len(components)} components in {bundle}")


if __name__ == "__main__":
    main()
