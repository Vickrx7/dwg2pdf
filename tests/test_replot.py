"""Regression tests for replotting CAD sheets in an existing project."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter

from plotset.documents import pdf_sheets
from plotset.project import open_project, save_project
from plotset.replot import replot_sheets


def write_page(path: Path, width: int) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width, 792)
    writer.write(path)


class ReplotTest(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        directory = Path(scratch)
        self.drawing = directory / "Floor Plans.dwg"
        self.drawing.touch()
        cached_plot = directory / "original-plot.pdf"
        cover_file = directory / "Cover.pdf"
        write_page(cached_plot, 612)
        write_page(cover_file, 500)
        first, = pdf_sheets(self.drawing, cached_plot, "A-101")
        second, = pdf_sheets(self.drawing, cached_plot, "A-102")
        cover, = pdf_sheets(cover_file, cover_file)

        project = directory / "Permit Set.plotset"
        save_project([second, cover, first, second], project)
        self.cache = directory / "cache"
        self.cache.mkdir()
        self.sheets = open_project(project, self.cache)

    def test_replots_a_saved_set_in_its_original_order(self):
        def convert(source, directory, executable, *, monochrome):
            self.assertEqual(source, self.drawing)
            self.assertEqual(executable, "dwg2dxf")
            self.assertTrue(monochrome)
            replacement = directory / "new-plot.pdf"
            write_page(replacement, 1191)
            return [("A-101", replacement), ("A-102", replacement)]

        with patch("plotset.replot.convert_dwg", side_effect=convert) as converter:
            updated = replot_sheets(self.sheets, self.cache, "dwg2dxf", True)
            converter.assert_called_once()

        self.assertEqual([sheet.title for sheet in updated], ["A-102", "Cover", "A-101", "A-102"])
        self.assertEqual([sheet.width for sheet in updated], [1191, 500, 1191, 1191])
        self.assertEqual(updated[0], updated[3])
        self.assertIs(updated[1], self.sheets[1])
        self.assertNotEqual(updated[0].pdf, self.sheets[0].pdf)

    def test_missing_layout_keeps_existing_cached_pages(self):
        cached_pages = {sheet.pdf: sheet.pdf.read_bytes() for sheet in self.sheets}
        cache_entries = set(self.cache.iterdir())

        def convert(source, directory, executable, *, monochrome):
            replacement = directory / "partial-plot.pdf"
            write_page(replacement, 1191)
            return [("A-101", replacement)]

        with patch("plotset.replot.convert_dwg", side_effect=convert):
            with self.assertRaisesRegex(ValueError, r"A-102.*Floor Plans\.dwg"):
                replot_sheets(self.sheets, self.cache, None, True)

        self.assertEqual(set(self.cache.iterdir()), cache_entries)
        self.assertEqual({path: path.read_bytes() for path in cached_pages}, cached_pages)
