"""Stage the pinned Windows x64 LibreDWG runtime with its corresponding source."""

import argparse
import hashlib
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path


LIBREDWG_RELEASE = "https://github.com/LibreDWG/libredwg/releases/download/0.15"
LIBICONV_SOURCE = "https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.18.tar.gz"
MSYS2_REVISION = (
    "https://raw.githubusercontent.com/msys2/MINGW-packages/"
    "f89ccd3564cceff9ed46d778c91f278381393c75"
)
MSYS2_RECIPE = f"{MSYS2_REVISION}/mingw-w64-libiconv"
RECIPE_FILES = {
    "PKGBUILD": "4d9f62cdcd26dc0e2c1abe9c558239a273dc9668a00948cf3585fae86f3389d2",
    "0002-fix-cr-for-awk-in-configure.all.patch": "89d5c0f666e50a0186cfb142ba7b77e8fe1ac4d65bdfd9ae14ae8d2f0045a87c",
    "0003-add-cp65001-as-utf8-alias.patch": "cb2b1cca44c9b9bd11c3bd33997c10d22dff263542275324c88f34b59910ef87",
    "fix-pointer-buf.patch": "6b6e2393840f4dc6067587165777b1a07978f4c05247d7c1010a45ad251bbeeb",
    "iconv.pc": "56e7ec406bf42eb66b1d972f20d229f7a76ba00c38c7b4403bf348875704baae",
}


def download(url: str, digest: str, destination: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as response, destination.open("xb") as file:
        shutil.copyfileobj(response, file)
    with destination.open("rb") as file:
        actual = hashlib.file_digest(file, "sha256").hexdigest()
    if actual != digest:
        raise RuntimeError(f"SHA-256 verification failed for {destination.name}.")


def copy_source_notices(source: Path, directory: Path, names: dict[str, str]) -> None:
    directory.mkdir()
    with tarfile.open(source) as archive:
        for member, name in names.items():
            content = archive.extractfile(member)
            if content is None:
                raise RuntimeError(f"Could not find {member} in {source.name}.")
            with content, (directory / name).open("xb") as notice:
                shutil.copyfileobj(content, notice)


def stage(bundle: Path) -> None:
    destination = bundle / "LibreDWG"
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"The converter staging path already exists: {destination}")

    with tempfile.TemporaryDirectory(prefix=".libredwg-", dir=bundle) as temporary:
        work = Path(temporary)
        staged = work / "LibreDWG"
        sources = staged / "source"
        licenses = staged / "licenses"
        sources.mkdir(parents=True)
        licenses.mkdir()

        binary_name = "libredwg-0.15-win64.zip"
        binary = work / binary_name
        download(
            f"{LIBREDWG_RELEASE}/{binary_name}",
            "d1470a554df855d6adc6423e6e6dc564ff1ac64506d552c34816ce6b454e23da",
            binary,
        )
        with zipfile.ZipFile(binary) as archive:
            # These are the three non-system binaries in dwg2dxf's import tree.
            for name in ("dwg2dxf.exe", "libredwg-0.dll", "libiconv-2.dll"):
                with archive.open(name) as content, (staged / name).open("xb") as file:
                    shutil.copyfileobj(content, file)

        dwg_source = sources / "libredwg-0.15.tar.xz"
        download(
            f"{LIBREDWG_RELEASE}/{dwg_source.name}",
            "fa24ad4798fcb68ac3432bc6658f037a58d094bde764fa2ca32d86a25266b48d",
            dwg_source,
        )
        copy_source_notices(dwg_source, licenses / "LibreDWG", {
            "libredwg-0.15/COPYING": "COPYING",
            "libredwg-0.15/AUTHORS": "AUTHORS",
            "libredwg-0.15/README": "README",
        })

        iconv_source = sources / "libiconv-1.18.tar.gz"
        download(
            LIBICONV_SOURCE,
            "3b08f5f4f9b4eb82f151a7040bfd6fe6c6fb922efe4b1659c66ea933276965e8",
            iconv_source,
        )
        copy_source_notices(iconv_source, licenses / "libiconv", {
            "libiconv-1.18/COPYING": "COPYING",
            "libiconv-1.18/COPYING.LIB": "COPYING.LIB",
            "libiconv-1.18/README": "README",
            "libiconv-1.18/libcharset/COPYING.LIB": "libcharset-COPYING.LIB",
        })

        recipe = sources / "mingw-w64-libiconv"
        recipe.mkdir()
        for name, digest in RECIPE_FILES.items():
            download(f"{MSYS2_RECIPE}/{name}", digest, recipe / name)
        download(
            f"{MSYS2_REVISION}/LICENSE",
            "e08ac31ef517ea449b7f402ab7940c750127c1de0566458d8e80635be9fa4055",
            recipe / "LICENSE",
        )

        (staged / "SOURCE.txt").write_text(
            "LibreDWG 0.15 and its libiconv runtime\n\n"
            "This converter runs as a separate program. dwg2dxf.exe and\n"
            "libredwg-0.dll are from the official LibreDWG 0.15 Windows x64\n"
            "release. LibreDWG is licensed under GNU GPL version 3 or later.\n"
            f"Binary release: {LIBREDWG_RELEASE}/{binary_name}\n"
            "The accompanying source/libredwg-0.15.tar.xz contains the source\n"
            "and the upstream configuration and build scripts. See README\n"
            "in that archive for the MinGW build instructions.\n\n"
            "libiconv-2.dll from that same ZIP is GNU libiconv 1.18, which\n"
            "is licensed under GNU LGPL version 2.1 or later. Corresponding\n"
            "source/libiconv-1.18.tar.gz and the MSYS2 1.18-1 MinGW64 package\n"
            "recipe and patches in source/mingw-w64-libiconv accompany it.\n"
            f"Upstream source: {LIBICONV_SOURCE}\n"
            f"Package recipe: {MSYS2_RECIPE}/PKGBUILD\n"
            "The DLL is loaded separately and can be replaced with a\n"
            "compatible version. See licenses/ for the license texts.\n",
            encoding="utf-8",
        )
        staged.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="Existing Plotset application folder")
    stage(parser.parse_args().bundle)
