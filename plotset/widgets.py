from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QListWidget,
    QScrollArea,
    QStyledItemDelegate,
)

from .documents import Sheet

SHEET_ROLE = Qt.ItemDataRole.UserRole
MIDDLE = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
ACCENTS = {
    ".dwg": ("#e0eaff", "#244fad"),
    ".dxf": ("#e0f1ee", "#24635f"),
    ".pdf": ("#f8eae7", "#945347"),
}


def page_image(document: QPdfDocument, page: int, bounds: QSize) -> QImage:
    size = document.pagePointSize(page).toSize()
    if not size.isValid() or not bounds.isValid():
        return QImage()
    return document.render(page, size.scaled(bounds, Qt.AspectRatioMode.KeepAspectRatio))


class SheetList(QListWidget):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Sheets in export order")
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSpacing(3)
        self.setUniformItemSizes(True)
        self.setItemDelegate(SheetDelegate(self))


class SheetDelegate(QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.thumbnails: OrderedDict[tuple[Path, int], QImage] = OrderedDict()

    def sizeHint(self, option, index):
        return QSize(302, 68)

    def thumbnail(self, sheet: Sheet) -> QImage:
        key = (sheet.pdf, sheet.page)
        if key not in self.thumbnails:
            if len(self.thumbnails) >= 128:
                self.thumbnails.popitem(last=False)
            document = QPdfDocument()
            image = QImage()
            if document.load(str(sheet.pdf)) == QPdfDocument.Error.None_:
                image = page_image(document, sheet.page, QSize(112, 78))
                document.close()
            self.thumbnails[key] = image
        self.thumbnails.move_to_end(key)
        return self.thumbnails[key]

    def paint(self, painter, option, index):
        from PySide6.QtWidgets import QStyle

        sheet = index.data(SHEET_ROLE)
        rect = option.rect.adjusted(2, 1, -3, -1)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if selected or hovered:
            painter.setBrush(QColor("#eaf1ff" if selected else "#eff3f9"))
            painter.setPen(QPen(QColor("#bcd0fc" if selected else "#eff3f9")))
            painter.drawRoundedRect(rect, 8, 8)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#155eef"))
            painter.drawRoundedRect(QRect(rect.left() + 1, rect.top() + 14, 3, 36), 1, 1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#8a99af"))
        for column in range(2):
            for row in range(3):
                painter.drawEllipse(rect.left() + 11 + column * 4, rect.top() + 28 + row * 4, 2, 2)
        thumb = QRect(rect.left() + 28, rect.top() + 14, 58, 40)
        painter.setBrush(QColor("white"))
        painter.setPen(QColor("#d9e2ef"))
        painter.drawRoundedRect(thumb, 3, 3)
        image = self.thumbnail(sheet)
        if not image.isNull():
            image_size = image.size().scaled(thumb.size() - QSize(4, 4), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(0, 0, image_size.width(), image_size.height())
            target.moveCenter(thumb.center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(target, image)

        extension = sheet.source.suffix.lower()
        color, text_color = ACCENTS.get(extension, ACCENTS[".pdf"])
        badge = QRect(rect.right() - 41, rect.top() + 23, 32, 19)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(badge, 4, 4)
        font = QFont(option.font)
        font.setPixelSize(9)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(text_color))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, extension[1:].upper()[:4])

        text_x = thumb.right() + 10
        text_width = max(0, badge.left() - text_x - 8)
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(QColor("#162237"))
        elision = Qt.TextElideMode.ElideMiddle if " — Page " in sheet.title else Qt.TextElideMode.ElideRight
        title = painter.fontMetrics().elidedText(sheet.title, elision, text_width)
        painter.drawText(QRect(text_x, rect.top() + 13, text_width, 20), MIDDLE, title)
        font.setBold(False)
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(QColor("#52627a"))
        source = painter.fontMetrics().elidedText(sheet.source.name, Qt.TextElideMode.ElideMiddle, text_width)
        painter.drawText(QRect(text_x, rect.top() + 35, text_width, 18), MIDDLE, source)
        painter.restore()


class PagePreview(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setObjectName("pagePreview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.paper = QLabel()
        self.paper.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.paper.setWordWrap(True)
        self.paper.setObjectName("pagePaper")
        self.setWidget(self.paper)
        self.document = QPdfDocument(self)
        self.pdf_file = QFile(self)
        self.sheet = None
        self.zoom = 1.0
        self.refresh = QTimer(self, singleShot=True, interval=75)
        self.refresh.timeout.connect(self.render)
        self.show_sheet(None)

    def show_sheet(self, sheet: Sheet | None):
        prior = self.sheet
        if self.document.status() != QPdfDocument.Status.Ready or prior is None or sheet is None or prior.pdf != sheet.pdf:
            self.document.close()
            self.pdf_file.close()
            if sheet is not None:
                # Loading by filename leaves Qt's own file handle open after close().
                self.pdf_file.setFileName(str(sheet.pdf))
                if self.pdf_file.open(QIODevice.OpenModeFlag.ReadOnly):
                    self.document.load(self.pdf_file)
                    if self.document.status() != QPdfDocument.Status.Ready:
                        self.document.close()
                        self.pdf_file.close()
        self.sheet = sheet
        self.render()

    def set_zoom(self, value: float):
        self.zoom = min(3.0, max(0.5, value))
        self.render()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh.start()

    def render(self):
        self.paper.clear()
        if self.sheet is None or self.document.status() != QPdfDocument.Status.Ready:
            self.paper.setProperty("empty", True)
            self.paper.style().unpolish(self.paper)
            self.paper.style().polish(self.paper)
            self.paper.resize(390, 100)
            self.paper.setText(
                "Import DWG, DXF, or PDF files\nto start your sheet set."
                if self.sheet is None
                else "This page could not be previewed."
            )
            return

        self.paper.setProperty("empty", False)
        self.paper.style().unpolish(self.paper)
        self.paper.style().polish(self.paper)
        margins = QSize(58, 52)
        bounds = (self.maximumViewportSize() - margins).expandedTo(QSize(160, 120))
        render_scale = min(2.0, self.devicePixelRatioF())
        bounds = (bounds * self.zoom * render_scale).boundedTo(QSize(4800, 4800))
        image = page_image(self.document, self.sheet.page, bounds)
        if image.isNull():
            self.paper.resize(300, 100)
            self.paper.setText("This page could not be previewed.")
            return
        pixmap = QPixmap(image.size())
        pixmap.fill(Qt.GlobalColor.white)
        painter = QPainter(pixmap)
        painter.drawImage(0, 0, image)
        painter.end()
        pixmap.setDevicePixelRatio(render_scale)
        self.paper.setPixmap(pixmap)
        self.paper.resize(pixmap.deviceIndependentSize().toSize())


STYLE = """
QMainWindow, QDialog { background: #ffffff; color: #162237; }
QWidget { font-size: 13px; color: #162237; }
QLabel { background: transparent; }
QLabel[muted="true"] { color: #53637b; }
QLabel[heading="true"] { font-size: 20px; font-weight: 700; }
QLabel[previewHeading="true"] { font-size: 17px; font-weight: 700; }
QLabel#brand { font-size: 20px; font-weight: 750; }
QLabel#mark { color: white; background: #155eef; border-radius: 7px; font-size: 21px; font-weight: 700; }
QLabel#local { color: #27634e; font-weight: 600; }
QFrame#toolbar, QFrame#previewBar, QFrame#footer { background: white; }
QFrame#toolbar, QFrame#previewBar { border-bottom: 1px solid #e0e7ef; }
QFrame#footer { border-top: 1px solid #e0e7ef; }
QFrame#sidebar { background: #f8fafc; border-right: 1px solid #e0e7ef; }
QFrame#zoomBar { background: #222e40; }
QFrame#zoomBar QLabel { color: #ebf1fa; }
QScrollArea#pagePreview, QScrollArea#pagePreview > QWidget > QWidget { background: #222e40; }
QLabel#pagePaper { background: #ffffff; }
QLabel#pagePaper[empty="true"] { color: #dce7f8; background: #263449; border: 1px solid #3a4b66; border-radius: 11px; font-size: 16px; }
QListWidget { background: #f8fafc; border: 0; outline: 0; }
QPushButton, QToolButton, QComboBox, QLineEdit {
    background: white; border: 1px solid #dce3ed; border-radius: 7px; padding: 6px 10px; min-height: 20px;
}
QLineEdit { selection-background-color: #155eef; }
QPushButton { font-weight: 600; }
QPushButton:hover, QToolButton:hover, QComboBox:hover { background: #edf3fb; }
QPushButton:disabled, QToolButton:disabled, QComboBox:disabled { color: #69788d; background: #f0f3f7; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QToolButton:focus { border-color: #6893f7; }
QPushButton[primary="true"] { background: #155eef; border-color: #155eef; color: white; padding: 7px 13px; }
QPushButton[primary="true"]:hover { background: #084ccf; }
QPushButton[primary="true"]:disabled { background: #e2e9f6; border-color: #e2e9f6; color: #596e90; }
QPushButton[dark="true"] { background: #192538; border: 1px solid #455674; color: #edf3fb; padding: 3px 9px; min-height: 17px; }
QPushButton[dark="true"]:hover { background: #344760; }
QFrame[card="true"] { border: 1px solid #dce3ed; background: #f8fafc; border-radius: 8px; }
QMenu { padding: 4px; }
"""
