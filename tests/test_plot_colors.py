"""Regression checks for the ink policy from DXF import to PDF export."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtPdf import QPdfDocument

from plotset.cad import convert_dxf
from plotset.documents import pdf_sheets, write_book, write_separate


SOURCE_INKS = {
    "Yellow": (255, 255, 0),
    "Green": (0, 255, 0),
    "Red": (255, 0, 0),
}
BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)
FILL_OPERATORS = {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
STROKE_OPERATORS = {b"S", b"s", b"B", b"B*", b"b", b"b*"}
GEOMETRY_OPERATORS = FILL_OPERATORS | STROKE_OPERATORS | {b"m", b"l", b"c", b"v", b"y", b"h", b"re", b"cm", b"W", b"W*", b"w"}


def make_drawing(path: Path) -> None:
    drawing = ezdxf.new("R2010")
    model = drawing.modelspace()
    for index, (label, color) in enumerate(SOURCE_INKS.items()):
        rgb = ezdxf.colors.rgb2int(color)
        y = index * 16
        model.add_line((0, y), (100, y), dxfattribs={"true_color": rgb, "lineweight": 211})
        model.add_text(label, dxfattribs={"true_color": rgb, "insert": (0, y + 4), "height": 5})
    drawing.saveas(path)


def pdf_page_info(path: Path, index: int = 0):
    with path.open("rb") as stream:
        reader = PdfReader(stream)
        page = reader.pages[index]
        fills, strokes = set(), set()
        geometry = []
        fill = stroke = BLACK
        states = []
        for operands, operator in page.get_contents().operations:
            if operator == b"q":
                states.append((fill, stroke))
            elif operator == b"Q":
                fill, stroke = states.pop()
            elif operator in (b"RG", b"rg", b"G", b"g"):
                rgb = tuple(float(value) for value in operands)
                if len(rgb) == 1:
                    rgb *= 3
                if operator in (b"RG", b"G"):
                    stroke = rgb
                else:
                    fill = rgb
            if operator in FILL_OPERATORS:
                fills.add(fill)
            if operator in STROKE_OPERATORS:
                strokes.add(stroke)
            if operator in GEOMETRY_OPERATORS:
                geometry.append((operator, tuple(operands)))
        dimensions = float(page.mediabox.width), float(page.mediabox.height)
        return len(reader.pages), dimensions, geometry, fills, strokes


def assert_black_vector_pdf(path: Path) -> None:
    pages, _, geometry, fills, strokes = pdf_page_info(path)
    if pages != 1 or not {b"m", b"l", b"S", b"f"} <= {operator for operator, _ in geometry}:
        raise AssertionError(f"Expected one page with vector drawings and text in {path.name}.")
    if BLACK not in fills or BLACK not in strokes or (fills | strokes) - {BLACK, WHITE}:
        raise AssertionError(f"Expected solid black vector fills and strokes on white paper in {path.name}.")


class PrintInkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def rendered_ink(self, path: Path, index: int = 0) -> set[tuple[int, int, int]]:
        document = QPdfDocument()
        try:
            self.assertEqual(document.load(str(path)), QPdfDocument.Error.None_)
            size = document.pagePointSize(index).toSize().scaled(QSize(1100, 1100), Qt.AspectRatioMode.KeepAspectRatio)
            image = document.render(index, size).convertToFormat(QImage.Format.Format_RGB888)
            self.assertFalse(image.isNull())
            pixels = Image.frombytes(
                "RGB", (image.width(), image.height()), image.constBits(), "raw", "RGB", image.bytesPerLine(),
            )
            return {pixel for _, pixel in pixels.getcolors(maxcolors=pixels.width * pixels.height)}
        finally:
            document.close()

    def assert_preserved_page(self, actual, original, page_count):
        self.assertEqual(actual[0], page_count)
        for size, original_size in zip(actual[1], original[1]):
            # pypdf rounds PDF numbers when writing destination page dictionaries.
            self.assertAlmostEqual(size, original_size, places=4)
        self.assertEqual(actual[2:], original[2:])

    def test_black_plot_default_and_source_color_opt_in(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = root / "bright inks.dxf"
            make_drawing(source)
            [(black_name, black_pdf)] = convert_dxf(source, root / "black")
            [(color_name, color_pdf)] = convert_dxf(source, root / "color", monochrome=False)
            self.assertEqual(black_name, color_name)

            black = pdf_page_info(black_pdf)
            color = pdf_page_info(color_pdf)
            assert_black_vector_pdf(black_pdf)
            self.assertEqual(black[:3], color[:3])
            self.assertAlmostEqual(black[1][0], 420 / 25.4 * 72, places=4)
            self.assertAlmostEqual(black[1][1], 297 / 25.4 * 72, places=4)

            source_vector_colors = {tuple(channel / 255 for channel in ink) for ink in SOURCE_INKS.values()}
            self.assertTrue(source_vector_colors <= color[3])
            self.assertTrue(source_vector_colors <= color[4])

            black_pixels = self.rendered_ink(black_pdf)
            color_pixels = self.rendered_ink(color_pdf)
            self.assertIn((0, 0, 0), black_pixels)
            self.assertIn((255, 255, 255), black_pixels)
            self.assertTrue(all(red == green == blue for red, green, blue in black_pixels))
            self.assertTrue(set(SOURCE_INKS.values()) <= color_pixels)

            sheets = pdf_sheets(source, color_pdf, "Source color") + pdf_sheets(source, black_pdf, "Black")
            book = root / "Book.pdf"
            write_book(sheets, book)
            self.assert_preserved_page(pdf_page_info(book, 0), color, 2)
            self.assert_preserved_page(pdf_page_info(book, 1), black, 2)
            separate = root / "sheets"
            separate.mkdir()
            color_sheet, black_sheet = write_separate(sheets, separate)
            self.assert_preserved_page(pdf_page_info(color_sheet), color, 1)
            self.assert_preserved_page(pdf_page_info(black_sheet), black, 1)


if __name__ == "__main__":
    unittest.main()
