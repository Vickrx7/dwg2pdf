import os
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from PySide6.QtCore import QSettings, QThread, QTimer, Qt, Slot
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .documents import Sheet, pdf_sheets, write_book, write_separate
from .project import open_project, save_project
from .replot import CAD_SUFFIXES, render_cad_sheets, replot_sheets
from .widgets import SHEET_ROLE, STYLE, PagePreview, SheetList

SUPPORTED = CAD_SUFFIXES | {".pdf"}
IMPORT_FILTER = "Drawings and PDFs (*.dwg *.DWG *.dxf *.DXF *.pdf *.PDF)"
PROJECT_FILTER = "Plotset projects (*.plotset)"
DRAWING_NOTE = (
    "DWG sheets are fit to the page. Check the preview for fonts, references, "
    "and plot styles. Import a PDF plotted from AutoCAD for an exact plotted scale."
)


def label(text: str = "", **style) -> QLabel:
    value = QLabel(text)
    value.setTextFormat(Qt.TextFormat.PlainText)
    for key, setting in style.items():
        value.setProperty(key, setting)
    return value


def button(text: str, action: Callable, *, primary: bool = False) -> QPushButton:
    control = QPushButton(text)
    control.setProperty("primary", primary)
    control.clicked.connect(action)
    return control


def bar(name: str, margins: tuple[int, int, int, int]) -> tuple[QFrame, QHBoxLayout]:
    frame = QFrame(objectName=name)
    row = QHBoxLayout(frame)
    row.setContentsMargins(*margins)
    return frame, row


def inches(points: float) -> str:
    return f"{points / 72:.2f}".rstrip("0").rstrip(".")


def page_info(sheet: Sheet) -> str:
    return f"{inches(sheet.width)} × {inches(sheet.height)} in"


def natural_key(text: str) -> tuple:
    return tuple(int(part) if i % 2 else part.casefold() for i, part in enumerate(re.split(r"(\d+)", text)))


class Job(QThread):
    def __init__(self, operation: Callable, success: Callable, parent: QWidget):
        super().__init__(parent)
        self.operation = operation
        self.success = success
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.operation()
        except Exception as error:
            self.error = str(error) or type(error).__name__


class LayoutDialog(QDialog):
    def __init__(self, source: Path, sheets: list[Sheet], parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Choose drawings to add")
        self.resize(510, min(640, 192 + len(sheets) * 44))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 17)
        layout.addWidget(label("Choose drawings to add", heading=True))
        description = label(source.name + " · Choose which layouts become sheets.", muted=True)
        description.setWordWrap(True)
        layout.addWidget(description)
        choices = QScrollArea(widgetResizable=True)
        group = QFrame()
        group.setProperty("card", True)
        rows = QVBoxLayout(group)
        rows.setContentsMargins(11, 10, 11, 10)
        self.checks = []
        for sheet in sheets:
            row = QHBoxLayout()
            check = QCheckBox(sheet.title, checked=True)
            row.addWidget(check, 1)
            row.addWidget(label(page_info(sheet), muted=True))
            rows.addLayout(row)
            self.checks.append((check, sheet))
        rows.addStretch()
        choices.setWidget(group)
        choices.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(choices, 1)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.add_button = actions.button(QDialogButtonBox.StandardButton.Ok)
        self.add_button.setProperty("primary", True)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        for check, _ in self.checks:
            check.toggled.connect(self.update_count)
        layout.addWidget(actions)
        self.update_count()

    def selected(self) -> list[Sheet]:
        return [sheet for check, sheet in self.checks if check.isChecked()]

    def update_count(self):
        count = len(self.selected())
        self.add_button.setText(f"Add {count} {'sheet' if count == 1 else 'sheets'}")
        self.add_button.setEnabled(count > 0)


class ExportDialog(QDialog):
    def __init__(self, sheets: Sequence[Sheet], parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Export PDF")
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 17)
        layout.setSpacing(10)
        layout.addWidget(label("Export PDF", heading=True))
        layout.addWidget(label(f"Export {len(sheets)} {'sheet' if len(sheets) == 1 else 'sheets'} in the current order.", muted=True))
        self.book = QRadioButton("PDF book", checked=True)
        self.separate = QRadioButton("Separate PDFs")
        self.output_modes = QButtonGroup(self)
        self.output_modes.addButton(self.book)
        self.output_modes.addButton(self.separate)
        for choice, description in [
            (self.book, "One PDF with all sheets in order"),
            (self.separate, "One PDF file per sheet"),
        ]:
            group = QFrame()
            group.setProperty("card", True)
            details = QVBoxLayout(group)
            details.addWidget(choice)
            details.addWidget(label(description, muted=True))
            layout.addWidget(group)
        layout.addWidget(label("Each sheet keeps its current page size.", muted=True))
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        export = actions.button(QDialogButtonBox.StandardButton.Ok)
        export.setText("Choose location")
        export.setProperty("primary", True)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Plotset")
        self.setObjectName("window")
        self.setStyleSheet("QWidget#window { background: white; }")
        self.resize(1320, 850)
        self.setMinimumSize(790, 550)
        self.setAcceptDrops(True)
        self.settings = QSettings("Plotset", "Plotset")
        self.cache = TemporaryDirectory(prefix="plotset-")
        self.project_path: Path | None = None
        self.dirty = False
        self.job: Job | None = None
        self.busy_text = ""
        self.status_text = ""
        self.build_ui()
        self.update_selection()

    def build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        toolbar, heading = bar("toolbar", (19, 9, 18, 9))
        mark = label("▱")
        mark.setObjectName("mark")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(31, 31)
        heading.addWidget(mark)
        brand = label("Plotset")
        brand.setObjectName("brand")
        heading.addWidget(brand)
        self.project_label = label("Untitled set", muted=True)
        heading.addSpacing(11)
        heading.addWidget(self.project_label, 1)
        local = label("●  Local workspace")
        local.setObjectName("local")
        heading.addWidget(local)
        self.project_actions = QToolButton(text="Project")
        self.project_actions.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        self.add_action(menu, "New set", self.new_set, QKeySequence.StandardKey.New)
        self.add_action(menu, "Open project…", self.choose_project, QKeySequence.StandardKey.Open)
        self.add_action(menu, "Save project…", self.save_set, QKeySequence.StandardKey.Save)
        self.add_action(menu, "Save project as…", lambda: self.save_set(save_as=True), QKeySequence.StandardKey.SaveAs)
        menu.addSeparator()
        styles = menu.addMenu("CAD plot style")
        style_group = QActionGroup(styles)
        use_black_ink = self.settings.value("cadMonochrome", True, bool)
        for title, monochrome in (("Black and white", True), ("Original colours", False)):
            action = styles.addAction(title)
            action.setCheckable(True)
            action.setData(monochrome)
            style_group.addAction(action)
            action.setChecked(monochrome == use_black_ink)
        style_group.triggered.connect(self.choose_plot_style)
        styles.addSeparator()
        self.replot_action = styles.addAction("Apply to current CAD sheets", self.replot_current)
        self.add_action(menu, "Select DWG converter…", self.choose_converter)
        self.add_action(menu, "Use default DWG converter", self.reset_converter)
        self.project_actions.setMenu(menu)
        heading.addWidget(self.project_actions)
        root.addWidget(toolbar)

        area = QHBoxLayout()
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(0)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(358)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(14, 18, 14, 11)
        sidebar_layout.setSpacing(10)
        top = QHBoxLayout()
        self.sheet_heading = label("Sheets", heading=True)
        top.addWidget(self.sheet_heading, 1)
        self.import_button = button("＋  Import files", self.choose_imports, primary=True)
        top.addWidget(self.import_button)
        sidebar_layout.addLayout(top)
        tools = QHBoxLayout()
        tools.addWidget(label("Sort by", muted=True))
        self.sort = QComboBox()
        self.sort.addItems(["Manual order", "Sheet number", "Source file"])
        self.sort.currentIndexChanged.connect(self.sort_items)
        tools.addWidget(self.sort)
        tools.addStretch()
        self.up = button("↑", lambda: self.move_sheet(-1))
        self.down = button("↓", lambda: self.move_sheet(1))
        for control, name in [(self.up, "Move selected sheet up"), (self.down, "Move selected sheet down")]:
            control.setAccessibleName(name)
            control.setToolTip(name)
            tools.addWidget(control)
        self.remove = button("Remove", self.remove_sheets)
        self.remove.setToolTip("Remove selected sheets from the set")
        tools.addWidget(self.remove)
        sidebar_layout.addLayout(tools)
        self.sheet_list = SheetList()
        self.sheet_list.currentItemChanged.connect(self.update_selection)
        self.sheet_list.itemSelectionChanged.connect(self.update_controls)
        self.sheet_list.model().rowsMoved.connect(self.list_reordered)
        sidebar_layout.addWidget(self.sheet_list, 1)
        sidebar_layout.addWidget(label("Drag sheets to change export order.", muted=True))
        area.addWidget(sidebar)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        preview_bar, preview_top = bar("previewBar", (19, 11, 16, 11))
        metadata = QVBoxLayout()
        metadata.setSpacing(4)
        self.sheet_title = label("Sheet preview", previewHeading=True)
        self.sheet_source = label("Select a sheet to preview it.", muted=True)
        metadata.addWidget(self.sheet_title)
        metadata.addWidget(self.sheet_source)
        preview_top.addLayout(metadata, 1)
        self.export_button = button("Export PDF", self.choose_export, primary=True)
        preview_top.addWidget(self.export_button)
        right.addWidget(preview_bar)

        self.preview = PagePreview()
        right.addWidget(self.preview, 1)
        zoom_bar, zoom_tools = bar("zoomBar", (12, 8, 12, 12))
        zoom_tools.addStretch()
        self.zoom_value = label("100%")
        self.zoom_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_value.setFixedWidth(46)
        for title, zoom_action in [
            ("−", lambda: self.set_zoom(self.preview.zoom / 1.2)),
            ("＋", lambda: self.set_zoom(self.preview.zoom * 1.2)),
            ("Fit sheet", lambda: self.set_zoom(1.0)),
        ]:
            if title == "＋":
                zoom_tools.addWidget(self.zoom_value)
            control = button(title, zoom_action)
            control.setProperty("dark", True)
            if title != "Fit sheet":
                control.setAccessibleName("Zoom out" if title == "−" else "Zoom in")
            zoom_tools.addWidget(control)
        zoom_tools.addStretch()
        right.addWidget(zoom_bar)
        area.addLayout(right, 1)
        root.addLayout(area, 1)

        footer, status = bar("footer", (15, 6, 14, 6))
        self.status_label = label(muted=True)
        status.addWidget(self.status_label, 1)
        self.previous = button("‹", lambda: self.step_sheet(-1))
        self.position_label = label(muted=True)
        self.next = button("›", lambda: self.step_sheet(1))
        self.previous.setAccessibleName("Previous sheet")
        self.next.setAccessibleName("Next sheet")
        status.addWidget(self.previous)
        status.addWidget(self.position_label)
        status.addWidget(self.next)
        root.addWidget(footer)

        self.add_action(self, "Import files", self.choose_imports, QKeySequence("Ctrl+I"))
        self.add_action(self, "Remove selected sheets", self.remove_sheets, QKeySequence(Qt.Key.Key_Delete))

    def add_action(self, target, title, method, shortcut=None):
        action = QAction(title, self)
        action.triggered.connect(method)
        if shortcut is not None:
            action.setShortcut(shortcut)
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            self.addAction(action)
        if target is not self:
            target.addAction(action)

    def sheets(self) -> list[Sheet]:
        return [self.sheet_list.item(i).data(SHEET_ROLE) for i in range(self.sheet_list.count())]

    def make_item(self, sheet: Sheet) -> QListWidgetItem:
        item = QListWidgetItem(sheet.title)
        item.setData(SHEET_ROLE, sheet)
        item.setToolTip(f"{sheet.title}\n{sheet.source.name} · {page_info(sheet)}")
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
        return item

    def update_controls(self):
        if not hasattr(self, "next"):
            return
        count, current = self.sheet_list.count(), self.sheet_list.currentRow()
        busy = self.job is not None
        one = len(self.sheet_list.selectedItems()) == 1 and current >= 0
        self.import_button.setEnabled(not busy)
        self.project_actions.setEnabled(not busy)
        self.export_button.setEnabled(count > 0 and not busy)
        self.sort.setEnabled(count > 1 and not busy)
        self.up.setEnabled(one and current > 0 and not busy)
        self.down.setEnabled(one and current < count - 1 and not busy)
        self.remove.setEnabled(bool(self.sheet_list.selectedItems()) and not busy)
        self.previous.setEnabled(current > 0)
        self.next.setEnabled(current >= 0 and current < count - 1)
        self.sheet_list.setDragEnabled(not busy)
        self.position_label.setText(f"Sheet {current + 1} of {count}" if current >= 0 else "No sheet selected")
        self.sheet_heading.setText(f"Sheets  {count}" if count else "Sheets")
        paths = {sheet.source for sheet in self.sheets()}
        self.replot_action.setEnabled(not busy and any(path.suffix.lower() in CAD_SUFFIXES for path in paths))
        sources = len(paths)
        summary = f"{count} {'sheet' if count == 1 else 'sheets'} · {sources} {'source file' if sources == 1 else 'source files'}"
        self.status_label.setText(self.busy_text or self.status_text or summary)

    def update_selection(self, *_):
        item = self.sheet_list.currentItem()
        sheet = item.data(SHEET_ROLE) if item else None
        self.sheet_title.setText(sheet.title if sheet else "Sheet preview")
        description = "Select a sheet to preview it."
        if sheet:
            description = f"{sheet.source.name}  /  {page_info(sheet)}"
            if sheet.source.suffix.lower() == ".dwg":
                description += "  /  Fit to page"
            self.sheet_source.setToolTip(DRAWING_NOTE if sheet.source.suffix.lower() == ".dwg" else description)
        else:
            self.sheet_source.setToolTip("")
        self.sheet_source.setText(description)
        self.preview.show_sheet(sheet)
        self.update_controls()

    def set_zoom(self, value: float):
        self.preview.set_zoom(value)
        self.zoom_value.setText(f"{round(self.preview.zoom * 100)}%")

    def step_sheet(self, offset: int):
        self.sheet_list.setCurrentRow(self.sheet_list.currentRow() + offset)

    def mark_dirty(self):
        self.dirty = True
        self.update_project_name()

    def update_project_name(self):
        name = self.project_path.stem if self.project_path else "Untitled set"
        self.project_label.setText(name + ("  •" if self.dirty else ""))
        self.setWindowTitle(f"Plotset · {name}" + (" *" if self.dirty else ""))

    def list_reordered(self, *_):
        self.sort.setCurrentIndex(0)
        self.status_text = ""
        self.mark_dirty()
        self.update_controls()

    def move_sheet(self, offset: int):
        origin = self.sheet_list.currentRow()
        target = origin + offset
        if self.job is not None or origin < 0 or not 0 <= target < self.sheet_list.count():
            return
        item = self.sheet_list.takeItem(origin)
        self.sheet_list.insertItem(target, item)
        self.sheet_list.setCurrentItem(item)
        self.list_reordered()

    def sort_items(self, mode: int):
        if mode == 0 or self.job is not None:
            return
        selected = self.sheet_list.currentItem()
        original = self.sheets()
        if mode == 1:
            key = lambda sheet: natural_key(sheet.title)
        else:
            key = lambda sheet: (natural_key(sheet.source.name), natural_key(sheet.title))
        ordered = sorted(original, key=key)
        if ordered == original:
            return
        current_sheet = selected.data(SHEET_ROLE) if selected else None
        self.replace_sheets(ordered, current_sheet)
        self.mark_dirty()

    def replace_sheets(self, sheets: list[Sheet], current: Sheet | None = None):
        self.sheet_list.blockSignals(True)
        try:
            self.sheet_list.clear()
            for sheet in sheets:
                self.sheet_list.addItem(self.make_item(sheet))
            if sheets:
                row = sheets.index(current) if current is not None and current in sheets else 0
                self.sheet_list.setCurrentRow(row)
        finally:
            self.sheet_list.blockSignals(False)
        self.update_selection()

    def remove_sheets(self):
        if self.job is not None:
            return
        selected = self.sheet_list.selectedItems()
        for item in selected:
            self.sheet_list.takeItem(self.sheet_list.row(item))
        if selected:
            self.status_text = ""
            self.mark_dirty()
            self.update_selection()

    def choose_imports(self):
        if self.job is not None:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Import drawings and PDFs", "", IMPORT_FILTER)
        self.import_files([Path(path) for path in paths])

    def choose_converter(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose dwg2dxf or a DWG-enabled LibreCAD executable")
        if path:
            self.settings.setValue("librecad", path)
            self.set_status("Selected DWG converter: " + Path(path).name)

    def reset_converter(self):
        self.settings.remove("librecad")
        self.set_status("Using the default DWG converter.")

    def choose_plot_style(self, action: QAction):
        self.settings.setValue("cadMonochrome", action.data())
        status = f"New CAD imports will use {action.text().lower()}."
        if self.replot_action.isEnabled():
            status += " Choose Apply to current CAD sheets to update this set."
        self.set_status(status)

    def cad_options(self) -> tuple[str | None, bool]:
        selected = self.settings.value("librecad", "", str)
        converter = os.environ.get("PLOTSET_LIBRECAD") or (selected if Path(selected).is_file() else None)
        return converter, self.settings.value("cadMonochrome", True, bool)

    def replot_current(self):
        if self.job is not None or not self.replot_action.isEnabled():
            return
        sheets = self.sheets()
        row = self.sheet_list.currentRow()
        converter, monochrome = self.cad_options()

        def apply(updated: list[Sheet]):
            self.replace_sheets(updated, updated[row] if row >= 0 else None)
            self.mark_dirty()
            self.set_status("Updated CAD sheets in " + ("black and white." if monochrome else "their original colours."))

        self.start_job(
            "Replotting CAD sheets from the original drawings…",
            lambda: replot_sheets(sheets, Path(self.cache.name), converter, monochrome), apply,
        )

    def import_files(self, paths: list[Path]):
        if not paths or self.job is not None:
            return
        converter, monochrome = self.cad_options()
        root = Path(self.cache.name)
        import_root = Path(mkdtemp(prefix="import-", dir=root))

        def prepare():
            results = []
            errors = []
            for index, source in enumerate(paths):
                directory = import_root / str(index)
                try:
                    directory.mkdir()
                    suffix = source.suffix.lower()
                    if suffix == ".pdf":
                        cached = directory / "input.pdf"
                        shutil.copyfile(source, cached)
                        converted = pdf_sheets(source, cached)
                    elif suffix in CAD_SUFFIXES:
                        converted = render_cad_sheets(source, directory, converter, monochrome)
                    else:
                        raise ValueError("Choose a DWG, DXF, or PDF file.")
                    results.append((source, converted))
                except Exception as error:
                    errors.append(f"{source.name}\n{error}")
            return results, errors

        self.start_job("Importing drawings and PDFs…", prepare, self.finish_import)

    def finish_import(self, result):
        results, errors = result
        added = []
        for source, sheets in results:
            if source.suffix.lower() in CAD_SUFFIXES and len(sheets) > 1:
                choices = LayoutDialog(source, sheets, self)
                if choices.exec() != QDialog.DialogCode.Accepted:
                    continue
                sheets = choices.selected()
            added.extend(sheets)
        if added:
            selected = self.sheet_list.currentItem()
            self.replace_sheets(self.sheets() + added, selected.data(SHEET_ROLE) if selected else added[0])
            self.sort.setCurrentIndex(0)
            self.mark_dirty()
        self.status_text = f"Imported {len(added)} {'sheet' if len(added) == 1 else 'sheets'}."
        if any(sheet.source.suffix.lower() == ".dwg" for sheet in added):
            self.status_text += " DWG sheets are fit to page. Verify the preview."
        if errors:
            message = QMessageBox(QMessageBox.Icon.Warning, "Import results", "Some files could not be imported.", parent=self)
            message.setInformativeText(errors[0] if len(errors) == 1 else f"{len(errors)} files failed. See details for each file.")
            if len(errors) > 1:
                message.setDetailedText("\n\n".join(errors))
            message.exec()

    def choose_export(self):
        sheets = self.sheets()
        if not sheets or self.job is not None:
            return
        dialog = ExportDialog(sheets, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.book.isChecked():
            title = (self.project_path.stem if self.project_path else "Drawing Set") + ".pdf"
            path, _ = QFileDialog.getSaveFileName(
                self, "Save PDF book", title, "PDF files (*.pdf)",
                options=QFileDialog.Option.DontConfirmOverwrite,
            )
            if path:
                destination = Path(path)
                if destination.suffix.lower() != ".pdf":
                    destination = destination.with_name(destination.name + ".pdf")
                self.start_job(
                    "Saving PDF book…", lambda: write_book(sheets, destination),
                    lambda _: self.set_status(f"Saved {len(sheets)} sheets to {destination.name}."),
                )
        else:
            directory = QFileDialog.getExistingDirectory(self, "Save separate PDFs in folder")
            if directory:
                self.start_job(
                    "Saving separate PDFs…", lambda: write_separate(sheets, Path(directory)),
                    lambda paths: self.set_status(f"Saved {len(paths)} PDFs to {directory}."),
                )

    def can_replace_project(self) -> bool:
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self, "Discard unsaved changes?", "Save changes to this sheet set before continuing?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_set()
        return answer == QMessageBox.StandardButton.Discard

    def new_set(self):
        if self.job is not None or not self.can_replace_project():
            return
        self.release_cache()
        self.cache = TemporaryDirectory(prefix="plotset-")
        self.project_path = None
        self.dirty = False
        self.status_text = ""
        self.sort.setCurrentIndex(0)
        self.replace_sheets([])
        self.update_project_name()

    def choose_project(self):
        if self.job is not None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open Plotset project", "", PROJECT_FILTER)
        if path:
            self.load_set(Path(path))

    def load_set(self, path: Path):
        if self.job is not None or not self.can_replace_project():
            return
        next_cache = TemporaryDirectory(prefix="plotset-")

        def restore():
            try:
                return open_project(path, Path(next_cache.name))
            except Exception:
                next_cache.cleanup()
                raise

        def opened(sheets):
            self.release_cache()
            self.cache = next_cache
            self.project_path = path
            self.dirty = False
            self.status_text = ""
            self.sort.setCurrentIndex(0)
            self.replace_sheets(sheets)
            self.update_project_name()

        self.start_job("Opening project…", restore, opened)

    def save_set(self, save_as: bool = False) -> bool:
        if self.job is not None:
            return False
        path = self.project_path
        if path is None or save_as:
            chosen, _ = QFileDialog.getSaveFileName(
                self, "Save Plotset project", str(path or "Drawing Set.plotset"), PROJECT_FILTER
            )
            if not chosen:
                return False
            path = Path(chosen)
            if path.suffix.lower() != ".plotset":
                path = path.with_name(path.name + ".plotset")
                if path.exists() and QMessageBox.question(
                    self, "Replace project?", f"Replace {path.name}?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) != QMessageBox.StandardButton.Yes:
                    return False
        try:
            save_project(self.sheets(), path)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Could not save project", str(error))
            return False
        self.project_path = path
        self.dirty = False
        self.update_project_name()
        self.set_status(f"Saved {path.name}.")
        return True

    def start_job(self, status: str, operation: Callable, success: Callable):
        if self.job is not None:
            return
        self.busy_text = status
        self.status_text = ""
        job = Job(operation, success, self)
        self.job = job
        job.finished.connect(self.finish_job)
        self.update_controls()
        job.start()

    @Slot()
    def finish_job(self):
        job, self.job = self.job, None
        self.busy_text = ""
        try:
            if job.error is None:
                job.success(job.result)
            else:
                self.set_status("Operation could not be completed.")
                QMessageBox.warning(self, "Plotset", job.error)
        finally:
            self.update_controls()
            job.deleteLater()

    def set_status(self, text: str):
        self.status_text = text
        self.update_controls()

    def release_cache(self):
        self.preview.show_sheet(None)
        self.sheet_list.itemDelegate().thumbnails.clear()
        self.cache.cleanup()

    def dragEnterEvent(self, event):
        if self.job is None and any(
            url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in SUPPORTED
            for url in event.mimeData().urls()
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [
            Path(url.toLocalFile()) for url in event.mimeData().urls()
            if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in SUPPORTED
        ]
        if paths and self.job is None:
            event.acceptProposedAction()
            self.import_files(paths)

    def closeEvent(self, event):
        if self.job is not None:
            self.set_status("Wait for the current operation to finish.")
            event.ignore()
        elif not self.can_replace_project():
            event.ignore()
        else:
            self.release_cache()
            event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Plotset")
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    if len(sys.argv) == 4 and sys.argv[1] == "--smoke-test":
        from .smoke import run

        return run(app, window, Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
    paths = [Path(arg).resolve() for arg in sys.argv[1:] if not arg.startswith("-")]
    if len(paths) == 1 and paths[0].suffix.lower() == ".plotset":
        QTimer.singleShot(0, lambda: window.load_set(paths[0]))
    elif paths:
        QTimer.singleShot(0, lambda: window.import_files(paths))
    return app.exec()
