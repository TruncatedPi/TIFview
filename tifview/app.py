from __future__ import annotations

import json
import os
import math
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSize, QPointF, QRectF
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QFontDatabase, QIcon, QImage,
    QPainter, QPainterPath, QPalette, QPen, QPixmap, QKeySequence, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFontComboBox, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QSlider, QSplitter, QTextEdit,
    QSpinBox, QTabWidget, QToolBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import __version__
from .model import ImageDocument
from .reader import load_image
from .render import RenderCancelled, grayscale, render
from .preview import PreviewCache, preview_key
from .editing import EditSession, CanvasPatch, raster_shape
from .drawlayer import convert_color
from .layerpanel import LayersPanel, _KEEP_SELECTION
from .layers import LayerStack
from .svg import Placement, SvgArtwork, SvgItem, export_svg, job_data, load_job, canvas_fit
from .vectorpanel import VectorsPanel
from .canvasdialog import CanvasSizeDialog
from .svglayer import svg_layer_reason
from .writer import SaveOptions, layer_preservation_reason, save_tiff_copy


ASYNC_PREVIEW_PIXELS = 2_000_000
CHANNEL_ID_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def _local_file_urls(mime_data) -> list[str]:
    if mime_data is None or not mime_data.hasUrls():
        return []
    return [url.toLocalFile() for url in mime_data.urls() if url.isLocalFile() and url.toLocalFile()]


class ImageView(QGraphicsView):
    zoom_changed = Signal(float)
    pixel_hovered = Signal(int, int)
    draw_requested = Signal(str, object, object)
    svg_moved = Signal(float, float)
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.image_item = QGraphicsPixmapItem()
        self.image_item.setTransformationMode(Qt.TransformationMode.FastTransformation)
        self.scene().addItem(self.image_item)
        self.setBackgroundBrush(QColor("#1e1e1e"))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.fitted = True
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        self.tool = "Pan"
        self.stroke_width = 3
        self.filled = False
        self.drawing_enabled = True
        self._drawing_start = None
        self._pan_position = None
        self._space_pan = False
        self._svg_dpi = None
        self._svg_drag_start = None
        self._svg_drag_base_transform = None
        self.preview_item = QGraphicsPathItem()
        self.preview_item.setZValue(1)
        self.scene().addItem(self.preview_item)
        self.svg_item = None
        self.svg_outline = QGraphicsRectItem()
        self.svg_outline.setZValue(3)
        self.svg_outline.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        outline_pen = QPen(QColor("#38bdf8"), 1.5, Qt.PenStyle.DashLine)
        outline_pen.setCosmetic(True)
        self.svg_outline.setPen(outline_pen)
        self.svg_outline.setBrush(Qt.BrushStyle.NoBrush)
        self.svg_outline.hide()
        self.scene().addItem(self.svg_outline)

    def update_svg_outline(self):
        if self.svg_item is not None and self.svg_item.isVisible():
            self.svg_outline.setRect(self.svg_item.boundingRect())
            self.svg_outline.setTransform(self.svg_item.transform())
            self.svg_outline.setVisible(True)
        else:
            self.svg_outline.setVisible(False)

    def set_svg(self, artwork=None, placement=None, dpi=None):
        self._svg_drag_start = None
        self._svg_drag_base_transform = None
        self._svg_dpi = dpi
        if self.svg_item is not None:
            self.scene().removeItem(self.svg_item)
            self.svg_item = None
        if artwork is not None:
            self.svg_item = SvgItem(artwork)
            self.scene().addItem(self.svg_item)
            self.svg_item.place(placement, dpi)
        self.update_svg_outline()

    def set_tool(self, tool):
        self.tool = tool
        self._drawing_start = None
        self._svg_drag_start = None
        self.preview_item.setPath(QPainterPath())
        if self._space_pan or tool == "Pan":
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_pan else Qt.CursorShape.ArrowCursor)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat() and self.tool != "Pan":
            self._space_pan = True
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat() and self._space_pan:
            self._space_pan = False
            self.set_tool(self.tool)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        if self._space_pan:
            self._space_pan = False
            self.set_tool(self.tool)
        super().focusOutEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_position = event.position().toPoint()
            event.accept()
            return
        if (self.tool == "Pan" and not self._space_pan and event.button() == Qt.MouseButton.LeftButton
                and self.svg_item is not None and self.svg_item.isVisible() and self._svg_dpi is not None):
            point = self.mapToScene(event.position().toPoint())
            if self.svg_item.sceneBoundingRect().contains(point):
                self._svg_drag_start = point
                self._svg_drag_base_transform = QTransform(self.svg_item.transform())
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        if self.tool != "Pan" and not self._space_pan and event.button() == Qt.MouseButton.LeftButton:
            if not self.drawing_enabled:
                event.accept()
                return
            point = self.mapToScene(event.position().toPoint())
            if self.image_item.pixmap().isNull() or not self.sceneRect().contains(point):
                event.accept()
                return
            if self.tool == "Text":
                self.draw_requested.emit(self.tool, (point.x(), point.y()), (point.x(), point.y()))
            else:
                self._drawing_start = point
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_position = None
            event.accept()
            return
        if self._svg_drag_start is not None and event.button() == Qt.MouseButton.LeftButton:
            delta = self.mapToScene(event.position().toPoint()) - self._svg_drag_start
            base_transform = self._svg_drag_base_transform
            self._svg_drag_start = None
            self._svg_drag_base_transform = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            if base_transform is not None and self.svg_item is not None:
                self.svg_item.setTransform(base_transform)
                self.update_svg_outline()
            if self._svg_dpi is not None and (abs(delta.x()) > 1e-6 or abs(delta.y()) > 1e-6):
                self.svg_moved.emit(delta.x() * 25.4 / self._svg_dpi[0],
                                    delta.y() * 25.4 / self._svg_dpi[1])
            event.accept()
            return
        if self._drawing_start is not None and event.button() == Qt.MouseButton.LeftButton:
            start = self._drawing_start
            end = self.mapToScene(event.position().toPoint())
            self._drawing_start = None
            self.preview_item.setPath(QPainterPath())
            self.draw_requested.emit(self.tool, (start.x(), start.y()), (end.x(), end.y()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def set_image(self, array: np.ndarray, reset: bool = False, source_size=None):
        h, w = array.shape[:2]
        image_format = QImage.Format.Format_Grayscale8 if array.ndim == 2 else QImage.Format.Format_RGB888
        image = QImage(array.data, w, h, array.strides[0], image_format).copy()
        if image.isNull():
            raise MemoryError("Not enough memory for this screen preview")
        self.image_item.setPixmap(QPixmap.fromImage(image))
        source_width, source_height = source_size or (w, h)
        self.image_item.setTransform(QTransform.fromScale(source_width / w, source_height / h))
        self.scene().setSceneRect(0, 0, source_width, source_height)
        if reset or self.fitted:
            self.fit_image()

    def clear_image(self, width, height):
        self.image_item.setPixmap(QPixmap())
        self.scene().setSceneRect(0, 0, width, height)
        self.fitted = True

    def emit_zoom(self):
        self.zoom_changed.emit(self.transform().m11() * self.viewport().devicePixelRatioF())

    def fit_image(self):
        if not self.image_item.pixmap().isNull():
            self.fitInView(self.image_item, Qt.AspectRatioMode.KeepAspectRatio)
        self.fitted = True
        self.emit_zoom()

    def actual_pixels(self):
        self.resetTransform()
        ratio = self.viewport().devicePixelRatioF()
        self.scale(1 / ratio, 1 / ratio)  # One source sample per physical display pixel.
        self.fitted = False
        self.emit_zoom()

    def zoom_by(self, factor: float):
        physical = self.transform().m11() * self.viewport().devicePixelRatioF()
        target = min(64., max(.005, physical * factor))
        self.scale(target / physical, target / physical)
        self.fitted = False
        self.emit_zoom()

    def wheelEvent(self, event):
        self.zoom_by(1.2 ** (event.angleDelta().y() / 120))
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit_image()

    def mouseMoveEvent(self, event):
        point = self.mapToScene(event.position().toPoint())
        # floor, since int(-0.5) would incorrectly inspect the first pixel.
        self.pixel_hovered.emit(int(np.floor(point.x())), int(np.floor(point.y())))
        if self._pan_position is not None:
            position = event.position().toPoint()
            delta = position - self._pan_position
            self._pan_position = position
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        if self._svg_drag_start is not None and self.svg_item is not None and self._svg_drag_base_transform is not None:
            delta = point - self._svg_drag_start
            moved = self._svg_drag_base_transform * QTransform.fromTranslate(delta.x(), delta.y())
            self.svg_item.setTransform(moved)
            self.svg_outline.setTransform(moved)
            event.accept()
            return
        if self._drawing_start is not None:
            path = QPainterPath()
            rect = QRectF(self._drawing_start, point).normalized()
            if self.tool == "Ellipse":
                path.addEllipse(rect)
            elif self.tool == "Box":
                path.addRect(rect)
            else:
                path.moveTo(self._drawing_start)
                path.lineTo(point)
            self.preview_item.setPath(path)
            self.preview_item.setPen(QPen(QColor("#00a6c4"), self.stroke_width))
            self.preview_item.setBrush(QColor(0, 166, 196, 80) if self.filled and self.tool != "Line" else Qt.BrushStyle.NoBrush)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event):
        if _local_file_urls(event.mimeData()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event):
        if _local_file_urls(event.mimeData()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event):
        paths = _local_file_urls(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
            return
        event.ignore()


class Loader(QThread):
    loaded = Signal(object, object)
    failed = Signal(str)

    def __init__(self, path: str):
        super().__init__()
        self.path = path

    def run(self):
        try:
            doc = load_image(self.path)
            visible = {c.index for c in doc.channels[:doc.base_count]}
            visible |= {c.index for c in doc.channels if c.kind == "Transparency"}
            # Make large documents selectable without waiting for their composite.
            preview = render(doc, visible=visible) if doc.width * doc.height <= ASYNC_PREVIEW_PIXELS else None
            self.loaded.emit(doc, preview)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class Saver(QThread):
    saved = Signal(str)
    failed = Signal(str)

    def __init__(self, original, edited, filename, options, overwrite, allow_source_change=False):
        super().__init__()
        self.arguments = original, edited, filename, options, overwrite, allow_source_change

    def run(self):
        try:
            path = save_tiff_copy(*self.arguments)
            self.saved.emit(str(path))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class LayerLoader(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, doc):
        super().__init__()
        self.doc = doc

    def run(self):
        try:
            self.loaded.emit(LayerStack.from_document(self.doc))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class LayerEditor(QThread):
    changed = Signal()
    failed = Signal(str)

    def __init__(self, edits, operation, args):
        super().__init__()
        self.edits, self.operation, self.args = edits, operation, args
        self.succeeded = False

    def run(self):
        try:
            getattr(self.edits, self.operation)(*self.args)
            self.succeeded = True
            self.changed.emit()
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class Previewer(QThread):
    loaded = Signal(object, object)
    failed = Signal(object, str)

    def __init__(self, doc, key, settings, stride=1):
        super().__init__()
        self.stride = stride
        if stride > 1 and "layer" not in settings:
            doc = replace(doc, samples=doc.display_samples[::stride, ::stride], orientation=1)
        self.doc, self.key, self.settings = doc, key, settings

    def run(self):
        try:
            if "layer" in self.settings:
                index = self.settings["layer"]
                stack, state = self.doc.layer_stack, self.doc.layer_state
                if index is None:
                    pixels = stack.render_composite(state.order, state.visible, stride=self.stride)
                else:
                    pixels = stack.render_layer(index, stride=self.stride)
            else:
                pixels = render(self.doc, **self.settings, cancelled=self.isInterruptionRequested)
            self.loaded.emit(self.key, pixels)
        except RenderCancelled:
            pass
        except Exception as exc:
            self.failed.emit(self.key, f"{type(exc).__name__}: {exc}")


class SpotDialog(QDialog):
    """Name and saved Photoshop display metadata; mask pixels are independent."""
    def __init__(self, title, name, color=(255, 255, 255), solidity=100, note="", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.color = tuple(color)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Spot name (saved exactly as entered)"))
        self.name = QLineEdit(name)
        self.name.selectAll()
        layout.addWidget(self.name)
        self.color_button = QPushButton()
        self.update_color_button()
        self.color_button.clicked.connect(self.choose_color)
        layout.addWidget(self.color_button)
        row = QHBoxLayout()
        row.addWidget(QLabel("Saved solidity"))
        self.solidity = QSpinBox()
        self.solidity.setRange(0, 100)
        self.solidity.setValue(solidity)
        self.solidity.setSuffix("%")
        row.addWidget(self.solidity)
        row.addStretch()
        layout.addLayout(row)
        explanation = QLabel(note + "\nThese properties are saved in the TIFF. Colour and solidity affect the "
                              "Photoshop preview; they do not change mask pixels or set printer ink density. "
                              "The sidebar display colour and overlay opacity are temporary viewing controls.")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(name.strip()))
        self.name.textChanged.connect(lambda text: buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(text.strip())))
        self.resize(460, 290)

    def update_color_button(self):
        r, g, b = self.color
        self.color_button.setText(f"Saved preview colour…  RGB {r}, {g}, {b}")
        swatch = QPixmap(18, 18)
        swatch.fill(QColor(*self.color))
        self.color_button.setIcon(QIcon(swatch))

    def choose_color(self):
        chosen = QColorDialog.getColor(QColor(*self.color), self, "Saved spot preview colour")
        if chosen.isValid():
            self.color = (chosen.red(), chosen.green(), chosen.blue())
            self.update_color_button()

    def values(self):
        return self.name.text(), self.color, self.solidity.value()


class CanvasFitDialog(QDialog):
    def __init__(self, doc, size, parent=None):
        super().__init__(parent)
        self.doc, self._fit_size = doc, size
        self.setWindowTitle("SVG needs a larger canvas")
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.background = QComboBox()
        self.background.addItems(["Transparent", "White"])
        layout.addWidget(QLabel("New canvas area"))
        layout.addWidget(self.background)
        self.anchor = QComboBox()
        self.anchor.addItems(["Keep image position", "Centre image in expanded canvas"])
        layout.addWidget(QLabel("Image placement"))
        layout.addWidget(self.anchor)
        self.anchor.currentIndexChanged.connect(self.update_summary)
        self.update_summary()
        notice = QLabel("Spot padding contains no ink. Compatible raster layers are retained; vector or other dependent layers may require a merged copy. The TIFF save dialog explains any layer limitation.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        buttons.addButton("Expand and import", QDialogButtonBox.ButtonRole.AcceptRole).clicked.connect(self.accept)
        buttons.addButton("Keep canvas", QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(lambda: self.done(2))
        layout.addWidget(buttons)
        self.resize(550, 350)

    def canvas_geometry(self):
        width, height, left, top = self._fit_size
        if self.anchor.currentIndex() == 1:
            left = max(left, width - self.doc.width - left)
            top = max(top, height - self.doc.height - top)
            width, height = self.doc.width + 2 * left, self.doc.height + 2 * top
        return width, height, left, top

    def update_summary(self, *_):
        width, height, _, _ = self.canvas_geometry()
        dx, dy = self.doc.metadata["dpi"]
        self.summary.setText(f"Image: {self.doc.width:,} × {self.doc.height:,} pixels\n"
                             f"Required canvas: {width:,} × {height:,} pixels\n"
                             f"{width * 25.4 / dx:.3f} × {height * 25.4 / dy:.3f} mm\n\n"
                             "Pixels and SVG keep their scale and alignment. Canvas expansion is undoable and saved with Save TIFF copy.")


class SvgSaveDialog(QDialog):
    def __init__(self, doc, parent=None, reason=None):
        super().__init__(parent)
        self.setWindowTitle("Include imported SVG")
        layout = QVBoxLayout(self)
        label = QLabel("The imported SVG is currently an overlay. Add it as a new Photoshop pixel layer "
                       f"to include it in the TIFF. Colours use the image's {doc.color_mode} colour mode and profile. "
                       "The layer uses the image's print resolution and supports hide/show and reordering.")
        label.setWordWrap(True)
        layout.addWidget(label)
        if reason:
            explanation = QLabel("Cannot add this SVG as a layer: " + reason)
            explanation.setWordWrap(True)
            layout.addWidget(explanation)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        add = buttons.addButton("Add SVG as layer and continue", QDialogButtonBox.ButtonRole.AcceptRole)
        add.clicked.connect(self.accept)
        add.setEnabled(reason is None)
        add.setDefault(reason is None)
        if (reason and doc.metadata.get("canvas_layer_reason") and doc.orientation == 1
                and doc.bits in (8, 16) and doc.color_mode in ("RGB", "CMYK", "Gray", "WhiteIsZero")
                and "outside" not in reason.lower() and "orientation" not in reason.lower()):
            buttons.addButton("Flatten old layers & add SVG", QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(lambda: self.done(3))
        buttons.addButton("Save without SVG", QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(lambda: self.done(2))
        layout.addWidget(buttons)
        self.resize(580, 180)


class TiffSaveDialog(QDialog):
    def __init__(self, original, edited, parent=None):
        super().__init__(parent)
        self.setWindowTitle("TIFF save settings")
        layout = QVBoxLayout(self)
        label = QLabel("Photoshop TIFF preset\nLZW image compression · Interleaved samples\n"
                       "IBM-PC byte order · Classic TIFF (BigTIFF off)\n"
                       "Original bit depth, print resolution, channels, transparency and ICC profile")
        label.setWordWrap(True)
        layout.addWidget(label)
        self.pyramid = QCheckBox("Save image pyramid (rebuild from edited pixels)")
        self.pyramid.setChecked(True)
        layout.addWidget(self.pyramid)
        self.verify = QCheckBox("Verify saved pixels after writing (slower on large files)")
        self.verify.setChecked(True)
        layout.addWidget(self.verify)
        self.layers = QCheckBox("Retain Photoshop layers")
        has_layers = bool(original.metadata.get("has_photoshop_layers") or edited.metadata.get("has_photoshop_layers")
                          or edited.generated_layer_data is not None)
        reason = layer_preservation_reason(original, edited)
        self.layers.setChecked(has_layers and reason is None)
        self.layers.setEnabled(has_layers and reason is None)
        layout.addWidget(self.layers)
        if reason:
            explanation = reason + "\nThis copy will contain the merged image and all channels without Photoshop layers. "
            if original.metadata.get("byte_order") == "IBM PC (little endian)":
                explanation += "To retain layers, undo the incompatible changes described above."
        elif has_layers:
            if edited.metadata.get("layer_composite_applied"):
                explanation = "Layer visibility and order are saved with matching merged channel pixels. Original layer pixels and their RLE/ZIP compression are preserved."
            else:
                explanation = "These spot-channel changes and saved-mask edits can retain the original layer block, including its existing RLE/ZIP compression."
        else:
            explanation = "The source has no Photoshop layers. All image and extra channel pixels are saved."
        if original.metadata.get("has_content_credentials"):
            explanation += "\nContent Credentials are omitted from the saved copy because this app cannot update their signature for the edited image."
        explanation += "\nThe source image stays untouched. Check the first edited copy in Photoshop and your RIP."
        notice = QLabel(explanation)
        notice.setWordWrap(True)
        layout.addWidget(notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(560, 300)

    def options(self):
        return SaveOptions(keep_layers=self.layers.isChecked(), pyramid=self.pyramid.isChecked(),
                           verify=self.verify.isChecked())


class ViewerWindow(QMainWindow):
    def __init__(self, initial_path: str | None = None):
        super().__init__()
        self.doc: ImageDocument | None = None
        self.loader: Loader | None = None
        self.saver: Saver | None = None
        self.previewer: Previewer | None = None
        self.layer_loader: LayerLoader | None = None
        self.layer_editor: LayerEditor | None = None
        self.preview_cache = PreviewCache()
        self._preview_version = 0
        self._requested_preview = self._displayed_preview = None
        self._pending_preview = None
        self._pending_save = None
        self._last_save_request = None
        self._layer_thumbnail_cache = {}
        self._close_after_preview = False
        self._save_after_svg = False
        self.edits: EditSession | None = None
        self.colors: dict[int, tuple[int, int, int]] = {}
        self._channel_preferences = {}
        self.setWindowTitle(f"TIFview {__version__} — channel and layer viewer")
        self.resize(1280, 820)
        self.setMinimumSize(820, 540)
        self.setAcceptDrops(True)

        self.open_action = QAction("Open…", self)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_action.triggered.connect(self.choose_file)
        self.save_action = QAction("Save TIFF copy…", self)
        self.save_action.setShortcuts([QKeySequence.StandardKey.Save, QKeySequence("Ctrl+Shift+S")])
        self.save_action.triggered.connect(self.choose_save)
        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self.undo)
        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.redo_action.triggered.connect(self.redo)
        self.fit_action = QAction("Fit", self)
        self.fit_action.setShortcuts([QKeySequence("F"), QKeySequence("Ctrl+0")])
        self.fit_action.triggered.connect(self.fit)
        self.actual_action = QAction("100%", self)
        self.actual_action.setShortcuts([QKeySequence("1"), QKeySequence("Ctrl+1")])
        self.actual_action.triggered.connect(self.actual)
        self.zoom_out_action = QAction("−", self)
        self.zoom_out_action.setShortcuts([QKeySequence("-"), QKeySequence("Ctrl+-")])
        self.zoom_out_action.triggered.connect(lambda: self.view.zoom_by(1 / 1.25))
        self.zoom_in_action = QAction("+", self)
        self.zoom_in_action.setShortcuts([QKeySequence("+"), QKeySequence("="), QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")])
        self.zoom_in_action.triggered.connect(lambda: self.view.zoom_by(1.25))
        self.metadata_action = QAction("File details…", self)
        self.metadata_action.triggered.connect(self.show_details)
        self.metadata_action.setEnabled(False)
        self.canvas_size_action = QAction("Canvas size…", self)
        self.canvas_size_action.setShortcut(QKeySequence("Ctrl+Alt+C"))
        self.canvas_size_action.triggered.connect(self.choose_canvas_size)

        toolbar = QToolBar("Viewer")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        for item in (self.open_action, self.save_action, self.undo_action, self.redo_action):
            toolbar.addAction(item)
        toolbar.addSeparator()
        for item in (self.fit_action, self.actual_action, self.zoom_out_action, self.zoom_in_action):
            toolbar.addAction(item)
        self.zoom_label = QLabel(" 100% ")
        toolbar.addWidget(self.zoom_label)
        toolbar.addSeparator()
        toolbar.addAction(self.metadata_action)
        toolbar.addAction(self.canvas_size_action)

        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(self.open_action)
        file_menu.addAction(self.save_action)
        file_menu.addSeparator()
        self.import_svg_action = QAction("Import SVG…", self)
        self.import_svg_action.setShortcut(QKeySequence("Ctrl+I"))
        self.import_svg_action.triggered.connect(self.choose_svg)
        file_menu.addAction(self.import_svg_action)
        self.load_job_action = QAction("Open alignment job…", self)
        self.load_job_action.triggered.connect(self.choose_alignment_job)
        file_menu.addAction(self.load_job_action)
        self.save_job_action = QAction("Save alignment job…", self)
        self.save_job_action.triggered.connect(self.choose_save_job)
        file_menu.addAction(self.save_job_action)
        self.export_svg_action = QAction("Export aligned SVG…", self)
        self.export_svg_action.triggered.connect(self.choose_export_svg)
        file_menu.addAction(self.export_svg_action)
        file_menu.addSeparator()
        file_menu.addAction(self.metadata_action)
        file_menu.addSeparator()
        exit_action = file_menu.addAction("Exit", self.close)
        exit_action.setShortcut(QKeySequence("Ctrl+Q"))

        edit_menu = self.menuBar().addMenu("Edit")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)

        image_menu = self.menuBar().addMenu("Image")
        image_menu.addAction(self.canvas_size_action)
        self.fit_svg_canvas_action = image_menu.addAction("Expand canvas to SVG…", self.fit_svg_canvas)

        layer_menu = self.menuBar().addMenu("Layer")
        self.import_svg_layer_action = layer_menu.addAction("Import SVG as layer…", self.choose_svg)
        self.svg_layer_action = QAction("Add SVG as layer…", self)
        self.svg_layer_action.triggered.connect(self.choose_svg_layer)
        layer_menu.addAction(self.svg_layer_action)
        self.flatten_action = layer_menu.addAction("Flatten to single layer", self.flatten_layers_action)
        layer_menu.addSeparator()
        self.move_layer_up_action = layer_menu.addAction("Move layer up", self.move_selected_layer_up)
        self.move_layer_up_action.setShortcut(QKeySequence("Ctrl+]"))
        self.move_layer_down_action = layer_menu.addAction("Move layer down", self.move_selected_layer_down)
        self.move_layer_down_action.setShortcut(QKeySequence("Ctrl+["))
        self.show_composite_action = layer_menu.addAction("Show full layer stack", self.show_layer_composite)

        self.spot_menu = self.menuBar().addMenu("Spots")
        self.new_spot_action = self.spot_menu.addAction("New spot…", self.new_spot)
        self.duplicate_spot_action = self.spot_menu.addAction("Duplicate spot…", self.duplicate_spot)
        self.spot_properties_action = self.spot_menu.addAction("Spot properties…", self.spot_properties)
        self.spot_menu.addSeparator()
        self.move_spot_up_action = self.spot_menu.addAction("Move spot up", lambda: self.move_spot(-1))
        self.move_spot_down_action = self.spot_menu.addAction("Move spot down", lambda: self.move_spot(1))
        self.spot_menu.addSeparator()
        self.delete_spot_action = self.spot_menu.addAction("Delete spot…", self.delete_spot)

        vector_menu = self.menuBar().addMenu("Vectors")
        vector_menu.addAction(self.import_svg_action)
        vector_menu.addAction(self.svg_layer_action)
        vector_menu.addAction(self.fit_svg_canvas_action)
        vector_menu.addAction(self.load_job_action)
        vector_menu.addAction(self.save_job_action)
        vector_menu.addAction(self.export_svg_action)
        vector_menu.addSeparator()
        self.remove_svg_action = vector_menu.addAction("Remove SVG", self.remove_svg)

        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction(self.fit_action)
        view_menu.addAction(self.actual_action)
        view_menu.addAction(self.zoom_in_action)
        view_menu.addAction(self.zoom_out_action)

        self.menuBar().addMenu("Help").addAction("About TIFview…", self.show_about)

        self.tool_strip = QToolBar("Tools")
        self.tool_strip.setMovable(False)
        self.tool_strip.setOrientation(Qt.Orientation.Vertical)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.tool_strip)
        self.tool_actions = QActionGroup(self)
        self.tool_actions.setExclusive(True)
        self.tool_action_map = {}
        for tool_name, label, tip in (
            ("Pan", "Move", "Hand / Move tool (pan canvas or drag SVG overlay; Spacebar pans while drawing)"),
            ("Box", "Box", "Rectangle tool"),
            ("Ellipse", "Ellipse", "Ellipse / Circle tool"),
            ("Line", "Line", "Line tool"),
            ("Text", "Text", "Text tool"),
        ):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setToolTip(tip)
            if tool_name == "Pan":
                act.setChecked(True)
            act.triggered.connect(lambda _checked=False, name=tool_name: self.tool_combo.setCurrentText(name))
            self.tool_actions.addAction(act)
            self.tool_strip.addAction(act)
            self.tool_action_map[tool_name] = act

        self.edit_toolbar = QToolBar("Pixel edits")
        self.edit_toolbar.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(self.edit_toolbar)
        self.tool_combo = QComboBox()
        self.tool_combo.addItems(["Pan", "Ellipse", "Box", "Line", "Text"])
        self.edit_toolbar.addWidget(QLabel("Tool "))
        self.edit_toolbar.addWidget(self.tool_combo)
        self.shade = QSpinBox()
        self.shade.setRange(0, 255)
        self.shade.setToolTip("Paint shade: 0 = black, maximum = white in the selected grayscale channel. Intermediate values paint gray.")
        self.shade_label = QLabel("  Shade ")
        self.shade_label_action = self.edit_toolbar.addWidget(self.shade_label)
        self.shade_action = self.edit_toolbar.addWidget(self.shade)
        self.draw_color = (0, 0, 0)
        self.draw_color_label = QLabel("  Colour ")
        self.draw_color_button = QPushButton()
        self.draw_color_button.setToolTip("Drawing colour for new pixel layer")
        self.draw_color_button.clicked.connect(self.choose_draw_color)
        self.update_draw_color_button()
        self.draw_color_label_action = self.edit_toolbar.addWidget(self.draw_color_label)
        self.draw_color_action = self.edit_toolbar.addWidget(self.draw_color_button)
        self.draw_color_label_action.setVisible(False)
        self.draw_color_action.setVisible(False)
        self.stroke = QSpinBox()
        self.stroke.setRange(1, 300)
        self.stroke.setValue(3)
        self.stroke.setSuffix(" px")
        self.stroke.setToolTip("Stroke width in original image pixels")
        self.edit_toolbar.addWidget(QLabel("  Width "))
        self.edit_toolbar.addWidget(self.stroke)
        self.fill = QCheckBox("Filled")
        self.edit_toolbar.addWidget(self.fill)
        self.text_size = QSpinBox()
        self.text_size.setRange(1, 1000)
        self.text_size.setValue(72)
        self.text_size.setSuffix(" px")
        self.edit_toolbar.addWidget(QLabel("  Text "))
        self.edit_toolbar.addWidget(self.text_size)
        self.font_combo = QFontComboBox()
        self.font_combo.setMaximumWidth(150)
        self.edit_toolbar.addWidget(self.font_combo)
        self.edit_toolbar_label = QLabel("  Select one channel to edit its pixels")
        self.edit_toolbar.addWidget(self.edit_toolbar_label)
        self.tool_combo.currentTextChanged.connect(self.change_tool)
        self.stroke.valueChanged.connect(self.drawing_style_changed)
        self.fill.toggled.connect(self.drawing_style_changed)

        sidebar = QWidget()
        sidebar_layout = QVBoxLayout(sidebar)
        self.file_label = QLabel("Open a TIFF to inspect its channels")
        self.file_label.setWordWrap(True)
        self.file_label.setStyleSheet("font-weight: 600; font-size: 14px;")
        sidebar_layout.addWidget(self.file_label)
        self.dimensions = QLabel("TIFF · PNG · JPEG · BMP · WebP")
        self.dimensions.setWordWrap(True)
        sidebar_layout.addWidget(self.dimensions)
        self.tabs = QTabWidget()
        sidebar_layout.addWidget(self.tabs, 1)
        self.layers_panel = LayersPanel()
        self.tabs.addTab(self.layers_panel, "Layers")
        self.channels_tab = QWidget()
        channel_layout = QVBoxLayout(self.channels_tab)
        channel_layout.setContentsMargins(0, 6, 0, 0)
        self.tabs.addTab(self.channels_tab, "Channels")
        # Keep channel display controls together when switching to layer pixels.
        layout = channel_layout
        layout.addWidget(QLabel("Channels · right-click for spot options"))
        self.channels = QTreeWidget()
        self.channels.setHeaderLabels(["Channel", "Type"])
        self.channels.setRootIsDecorated(False)
        self.channels.setIconSize(QSize(40, 24))
        self.channels.setColumnWidth(0, 185)
        self.channels.currentItemChanged.connect(self.selection_changed)
        self.channels.itemChanged.connect(self.visibility_changed)
        self.channels.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.channels.customContextMenuRequested.connect(self.show_spot_menu)
        layout.addWidget(self.channels, 1)
        self.style_combo = QComboBox()
        self.style_combo.addItems(["Grayscale channel", "Coloured mask"])
        self.style_combo.currentIndexChanged.connect(self.display_style_changed)
        layout.addWidget(self.style_combo)
        self.invert = QCheckBox("Invert selected channel display")
        self.invert.toggled.connect(lambda *_: self.refresh())
        layout.addWidget(self.invert)
        self.overlays = QCheckBox("Show extra-channel overlays")
        self.overlays.toggled.connect(lambda *_: self.refresh())
        layout.addWidget(self.overlays)
        self.color_button = QPushButton("Choose display colour…")
        self.color_button.clicked.connect(self.choose_color)
        layout.addWidget(self.color_button)
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(QLabel("Overlay opacity"))
        self.opacity_label = QLabel("65%")
        opacity_row.addWidget(self.opacity_label)
        layout.addLayout(opacity_row)
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(65)
        self.opacity.valueChanged.connect(self.opacity_changed)
        layout.addWidget(self.opacity)
        self.channel_info = QLabel("Select a channel for grayscale. Tick channels to change the composite.")
        self.channel_info.setWordWrap(True)
        layout.addWidget(self.channel_info)
        self.layers_panel.selection_changed.connect(self.layer_selection_changed)
        self.layers_panel.visibility_requested.connect(self.layer_visibility_changed)
        self.layers_panel.move_requested.connect(self.move_layer)
        self.layers_panel.reorder_requested.connect(self.move_layer_to)
        self.layers_panel.flatten_requested.connect(self.flatten_layers_action)
        self.layers_panel.import_svg_requested.connect(self.choose_svg)
        self.layers_panel.files_dropped.connect(self.handle_dropped_files)
        self.vectors_panel = VectorsPanel()
        self.tabs.addTab(self.vectors_panel, "Vectors")
        self.tabs.currentChanged.connect(self.tab_changed)
        self.vectors_panel.import_requested.connect(self.choose_svg)
        self.vectors_panel.load_requested.connect(self.choose_alignment_job)
        self.vectors_panel.save_requested.connect(self.choose_save_job)
        self.vectors_panel.export_requested.connect(self.choose_export_svg)
        self.vectors_panel.placement_changed.connect(self.svg_placement_changed)
        self.vectors_panel.placement_edited.connect(self.vector_edit_made)
        self.vectors_panel.remove_requested.connect(self.remove_svg)
        self.vectors_panel.expand_requested.connect(self.fit_svg_canvas)
        self.vectors_panel.center_requested.connect(self.center_svg_on_canvas)
        self.vectors_panel.fit_inside_requested.connect(self.fit_svg_inside_canvas)
        self.vectors_panel.layer_requested.connect(self.choose_svg_layer)
        self.vectors_panel.flatten_requested.connect(self.flatten_layers_action)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet("background: #4a3810; color: #fde68a; border: 1px solid #855e14; padding: 8px; border-radius: 3px;")
        self.notice.hide()
        sidebar_layout.addWidget(self.notice)
        self.view = ImageView()
        self.view.zoom_changed.connect(self.zoom_updated)
        self.view.pixel_hovered.connect(self.inspect_pixel)
        self.view.draw_requested.connect(self.apply_drawing)
        self.view.svg_moved.connect(self.vectors_panel.move_by)
        self.view.files_dropped.connect(self.handle_dropped_files)
        self.splitter = QSplitter()
        self.splitter.addWidget(self.view)
        self.splitter.addWidget(sidebar)
        self.splitter.setSizes([920, 360])
        self.setCentralWidget(self.splitter)
        self.version_label = QLabel(f"TIFview {__version__}")
        self.version_label.setToolTip(f"Running from: {self.application_location()}")
        self.statusBar().addPermanentWidget(self.version_label)
        self.statusBar().showMessage("Open or drop an image. Wheel: zoom · Drag: pan · F: fit · 1: actual pixels")
        self.set_controls()
        if initial_path:
            QTimer.singleShot(0, lambda: self.open_path(initial_path))

    def fit(self):
        self.view.fit_image()
        self.refresh()

    def actual(self):
        self.view.actual_pixels()
        self.refresh()

    def zoom_updated(self, value):
        self.zoom_label.setText(f" {value * 100:.1f}% ")
        if self.doc is not None and self._displayed_preview is not None:
            self.refresh()

    def choose_file(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open printing image", str(self.doc.path.parent) if self.doc else "",
            "Images (*.tif *.tiff *.png *.jpg *.jpeg *.bmp *.webp *.gif);;All files (*)")
        if filename:
            self.open_path(filename)

    def open_path(self, path: str):
        if self.loader is not None or self.saver is not None or self.previewer is not None or self.layer_busy():
            return
        if not self.confirm_discard():
            return
        self.open_action.setEnabled(False)
        self.statusBar().showMessage(f"Reading {Path(path).name}…")
        self.loader = Loader(path)
        self.loader.loaded.connect(self.accept_document)
        self.loader.failed.connect(self.load_failed)
        self.loader.finished.connect(self.load_finished)
        self.loader.start()
        self.set_controls()

    def load_finished(self):
        loader, self.loader = self.loader, None
        if loader:
            loader.deleteLater()
        self.open_action.setEnabled(True)
        self.set_controls()
        if self.doc:
            self._maybe_load_layers()
            self.refresh()

    def load_failed(self, message: str):
        QMessageBox.warning(self, "Could not open image", message)
        self.statusBar().showMessage("Image could not be opened")

    def accept_document(self, doc: ImageDocument, preview: np.ndarray):
        self._save_after_svg = False
        self._pending_save = None
        self._last_save_request = None
        self._last_tiff_copy = None
        self._layer_thumbnail_cache.clear()
        self.layers_panel.set_thumbnails({})
        self.view.set_svg()
        self.vectors_panel.set_artwork()
        self.doc = doc
        self.edits = EditSession(doc)
        self._last_edit_sequence = 0
        self.vectors_panel.bind_image(self.edits.state)
        self.tabs.blockSignals(True)
        self.tabs.setCurrentWidget(self.layers_panel)
        self.tabs.blockSignals(False)
        self.layers_panel.set_edit_reason(None)
        self.layers_panel.set_layers(None, selected=None)
        self._preview_version += 1
        if self.previewer is not None:
            self.previewer.requestInterruption()
        self.preview_cache.clear()
        self._requested_preview = self._displayed_preview = None
        self._pending_preview = None
        self.colors = {}
        self._channel_preferences = {}
        self.file_label.setText(doc.path.name)
        self.file_label.setToolTip(str(doc.path))
        self.update_dimensions()
        self.setWindowTitle(f"TIFview {__version__} — {doc.path.name}[*]")
        self.setWindowModified(False)
        self.rebuild_channels()
        self.invert.blockSignals(True)
        self.invert.setChecked(False)
        self.invert.blockSignals(False)
        self.overlays.blockSignals(True)
        self.overlays.setChecked(False)
        self.overlays.blockSignals(False)
        self.metadata_action.setEnabled(True)
        messages = list(doc.warnings)
        actionable = (
            any(c.kind == "Unknown" for c in doc.channels)
            or bool(doc.metadata.get("independent_page_count"))
            or any(any(word in w.lower() for word in (
                "unavailable", "could not", "withheld", "conflicting", "invalid", "truncated", "unknown"
            )) for w in messages)
        )
        if any(c.kind == "Unknown" for c in doc.channels):
            messages.insert(0, "Some extra samples have unknown types. File details explains the evidence.")
        summary = []
        if any(c.kind == "Unknown" for c in doc.channels):
            summary.append("Some channel types are unknown.")
        if doc.metadata.get("independent_page_count"):
            summary.append(f"{doc.metadata['independent_page_count']} additional TIFF page(s) cannot be saved safely.")
        if actionable:
            summary.append("See File details for reading and colour notes.")
        self.notice.setText("\n".join(summary))
        self.notice.setToolTip("\n\n".join(messages))
        self.notice.setVisible(actionable)
        self.set_controls()
        self.statusBar().showMessage("Source untouched · Wheel: zoom · Drag: pan · F: fit · 1: actual pixels")
        if preview is None:
            self.view.clear_image(doc.width, doc.height)
            self._maybe_load_layers()
            self.refresh()
        else:
            key, _ = self.preview_settings()
            self.preview_cache.put(key, preview)
            self._requested_preview = self._displayed_preview = key
            self.view.set_image(preview, reset=True)
            self._maybe_load_layers()

    def update_draw_color_button(self):
        r, g, b = self.draw_color
        self.draw_color_button.setText(f"RGB {r}, {g}, {b}")
        swatch = QPixmap(14, 14)
        swatch.fill(QColor(*self.draw_color))
        self.draw_color_button.setIcon(QIcon(swatch))

    def choose_draw_color(self):
        chosen = QColorDialog.getColor(QColor(*self.draw_color), self, "Choose layer drawing colour")
        if chosen.isValid():
            self.draw_color = (chosen.red(), chosen.green(), chosen.blue())
            self.update_draw_color_button()

    def change_tool(self, tool):
        if tool in self.tool_action_map:
            self.tool_actions.blockSignals(True)
            self.tool_action_map[tool].setChecked(True)
            self.tool_actions.blockSignals(False)
        self.view.set_tool(tool)
        if tool != "Pan":
            self.style_combo.setCurrentIndex(0)
        self.drawing_style_changed()

    def update_dimensions(self):
        doc = self.doc
        self.dimensions.setText(f"{doc.width:,} × {doc.height:,} px · {doc.bits}-bit {doc.color_mode}\n"
                                f"{len(doc.channels)} samples · {doc.samples.nbytes / 2**20:.1f} MiB raw")

    def layer_mode(self):
        return self.tabs.currentWidget() is self.layers_panel

    def channel_mode(self):
        return self.tabs.currentWidget() is self.channels_tab

    def install_svg(self, artwork, placement=None, dirty=True):
        if self.doc is None or not self.doc.metadata.get("dpi"):
            raise ValueError("The image needs a calibrated print resolution before SVG alignment. Set its DPI in Photoshop and reopen it.")
        placement = placement or Placement(width_mm=artwork.width_mm, height_mm=artwork.height_mm)
        self.view.set_svg(artwork, placement, self.doc.metadata["dpi"])
        self.vectors_panel.set_artwork(artwork, placement, dirty)
        self.tabs.setCurrentWidget(self.vectors_panel)
        self.setWindowModified(bool(self.edits and self.edits.dirty) or dirty)
        self.set_controls()

    def choose_svg(self):
        if self.doc is None:
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Import SVG overlay", str(self.doc.path.parent), "SVG (*.svg)")
        if filename:
            try:
                self.offer_svg_canvas(SvgArtwork.read(filename))
            except Exception as exc:
                QMessageBox.warning(self, "Could not import SVG", str(exc))

    def offer_svg_canvas(self, artwork, placement=None):
        placement = placement or Placement(width_mm=artwork.width_mm, height_mm=artwork.height_mm)
        size = canvas_fit(self.doc, artwork, placement)
        if size == (self.doc.width, self.doc.height, 0, 0):
            self.install_svg(artwork, placement)
            return
        dialog = CanvasFitDialog(self.doc, size, self)
        response = dialog.exec()
        if response == 2:
            self.install_svg(artwork, placement)
        elif response == QDialog.DialogCode.Accepted:
            width, height, left, top = dialog.canvas_geometry()
            dx, dy = self.doc.metadata["dpi"]
            shifted = replace(placement, x_mm=placement.x_mm + left * 25.4 / dx,
                              y_mm=placement.y_mm + top * 25.4 / dy)
            self._canvas_overlay = artwork, shifted
            self.perform_layer_change("expand_canvas", width, height, left, top,
                                      dialog.background.currentIndex() == 0)
        dialog.deleteLater()

    def choose_canvas_size(self):
        if not self.doc or self.loader or self.saver or self.layer_busy():
            return
        dialog = CanvasSizeDialog(self.doc, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.perform_layer_change("expand_canvas", *dialog.canvas_geometry(), dialog.background.currentIndex() == 0)
        dialog.deleteLater()

    def fit_svg_canvas(self):
        panel = self.vectors_panel
        if panel.artwork is not None:
            self.offer_svg_canvas(panel.artwork, panel.placement)

    def _svg_placed_rect_mm(self, artwork, placement):
        rect = artwork.full_rect(placement.width_mm, placement.height_mm)
        return QTransform().rotate(placement.angle).mapRect(rect)

    def center_svg_on_canvas(self):
        panel = self.vectors_panel
        if not self.doc or panel.artwork is None or panel.placement is None:
            return
        dx, dy = self.doc.metadata["dpi"]
        cw, ch = self.doc.width * 25.4 / dx, self.doc.height * 25.4 / dy
        bounds = self._svg_placed_rect_mm(panel.artwork, panel.placement)
        panel.set_placement(replace(
            panel.placement,
            x_mm=cw / 2 - bounds.center().x(),
            y_mm=ch / 2 - bounds.center().y(),
        ))

    def fit_svg_inside_canvas(self):
        panel = self.vectors_panel
        if not self.doc or panel.artwork is None or panel.placement is None:
            return
        dx, dy = self.doc.metadata["dpi"]
        cw, ch = self.doc.width * 25.4 / dx, self.doc.height * 25.4 / dy
        probe = replace(panel.placement, width_mm=panel.artwork.width_mm, height_mm=panel.artwork.height_mm)
        natural = self._svg_placed_rect_mm(panel.artwork, probe)
        if natural.width() <= 0 or natural.height() <= 0:
            return
        scale = min(cw / natural.width(), ch / natural.height())
        if not math.isfinite(scale) or scale <= 0:
            return
        scaled = replace(panel.placement, width_mm=panel.artwork.width_mm * scale,
                         height_mm=panel.artwork.height_mm * scale)
        bounds = self._svg_placed_rect_mm(panel.artwork, scaled)
        panel.set_placement(replace(
            scaled,
            x_mm=cw / 2 - bounds.center().x(),
            y_mm=ch / 2 - bounds.center().y(),
        ))

    def svg_placement_changed(self, placement):
        if self.view.svg_item is not None:
            self.view.svg_item.place(placement, self.doc.metadata["dpi"])
            self.view.update_svg_outline()
            self.setWindowModified(bool(self.edits and self.edits.dirty) or self.vectors_panel.dirty)
            self.set_controls()

    def vector_edit_made(self):
        if self.edits:
            self.edits.discard_redo()

    def remove_svg(self):
        self.view.set_svg()
        self.vectors_panel.set_artwork()
        self.setWindowModified(bool(self.edits and self.edits.dirty))
        self.set_controls()

    def choose_svg_layer(self):
        panel = self.vectors_panel
        if not self.doc or panel.artwork is None or self.loader or self.saver or self.layer_busy():
            return
        reason = svg_layer_reason(self.doc, panel.artwork, panel.placement)
        if reason:
            QMessageBox.warning(self, "Cannot add SVG layer", reason)
            return
        name, accepted = QInputDialog.getText(self, "Add SVG as pixel layer",
            f"Layer name\nRendered at the TIFF resolution in {self.doc.color_mode} colour mode.",
            text=Path(panel.artwork.name).stem)
        if accepted:
            self.perform_layer_change("add_svg_layer", panel.artwork, panel.placement, name)

    def continue_svg_save(self):
        if not self._save_after_svg:
            return
        if self.layer_busy() or self.previewer is not None:
            QTimer.singleShot(50, self.continue_svg_save)
            return
        self._save_after_svg = False
        self.choose_save()

    def choose_alignment_job(self):
        if self.doc is None:
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Open SVG alignment job", str(self.doc.path.parent), "TIFview job (*.tifview.json)")
        if filename:
            try:
                self.install_svg(*load_job(filename, self.doc), dirty=False)
            except Exception as exc:
                QMessageBox.warning(self, "Could not open alignment job", str(exc))

    def save_vector_file(self, filename, data):
        # Never let a sidecar/export replace the source image.
        import tempfile
        path = Path(filename)
        protected = {self.doc.path.resolve()}
        if self.vectors_panel.artwork and self.vectors_panel.artwork.source_path:
            protected.add(self.vectors_panel.artwork.source_path)
        if path.resolve() in protected:
            raise ValueError("Choose a separate output file; the source image must stay untouched.")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".tifview-", delete=False) as output:
                temporary = Path(output.name)
                output.write(data)
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def choose_save_job(self):
        panel = self.vectors_panel
        if self.doc is None or panel.artwork is None:
            return
        image_path = self._last_tiff_copy or self.doc.path
        initial = image_path.with_name(image_path.name + ".tifview.json")
        filename, _ = QFileDialog.getSaveFileName(self, "Save SVG alignment job", str(initial), "TIFview job (*.tifview.json)")
        if filename:
            try:
                if not filename.lower().endswith(".tifview.json"):
                    filename += ".tifview.json"
                data = job_data(self.doc, panel.artwork, panel.placement, image_path=image_path)
                self.save_vector_file(filename, json.dumps(data, indent=2).encode("utf-8"))
                panel.mark_saved()
                self.setWindowModified(bool(self.edits and self.edits.dirty))
                self.statusBar().showMessage("Saved SVG alignment job · TIFF pixel/layer edits are saved separately using Save TIFF copy")
            except Exception as exc:
                QMessageBox.warning(self, "Could not save alignment job", str(exc))

    def choose_export_svg(self):
        panel = self.vectors_panel
        if self.doc is None or panel.artwork is None:
            return
        initial = self.doc.path.with_name(self.doc.path.stem + ".aligned.svg")
        filename, _ = QFileDialog.getSaveFileName(self, "Export aligned SVG (includes hidden overlay)", str(initial), "SVG (*.svg)")
        if filename:
            try:
                if not Path(filename).suffix:
                    filename += ".svg"
                self.save_vector_file(filename, export_svg(self.doc, panel.artwork, panel.placement))
                self.statusBar().showMessage("Exported SVG at the image's physical page size · Cut paths remain vectors")
            except Exception as exc:
                QMessageBox.warning(self, "Could not export SVG", str(exc))

    def layer_busy(self):
        return (self.layer_loader is not None or self.layer_editor is not None or
                getattr(self, "_pending_layer_change", None) is not None)

    def _maybe_load_layers(self):
        if (self.layer_mode() and self.doc and self.doc.metadata.get("has_photoshop_layers")
                and self.doc.layer_stack is None and not self.doc.metadata.get("canvas_layer_reason")
                and not self.layer_busy() and self.saver is None and self.loader is None):
            self.layer_loader = LayerLoader(self.edits.original)
            self.layer_loader.loaded.connect(self.accept_layers)
            self.layer_loader.failed.connect(self.layers_failed)
            self.layer_loader.finished.connect(self.layers_finished)
            self.layer_loader.start()
            self.set_controls()
            self.layers_panel.notice.setText("Reading Photoshop layer records…")

    def tab_changed(self, *_):
        self.tool_combo.setCurrentIndex(0)
        self.set_controls()
        self._maybe_load_layers()
        self.refresh()

    def accept_layers(self, stack):
        self.edits.attach_layers(stack)
        self.doc = self.edits.document
        self.update_layers_panel()

    def layers_failed(self, message):
        self.layers_panel.set_edit_reason(message)
        self.statusBar().showMessage(f"Could not read Photoshop layers: {message}")

    def layers_finished(self):
        worker, self.layer_loader = self.layer_loader, None
        worker.deleteLater()
        self.set_controls()
        self.refresh()

    def _layer_thumbnail(self, stack, layer) -> QIcon | None:
        key = (id(stack), layer.index)
        if key in self._layer_thumbnail_cache:
            return self._layer_thumbnail_cache[key]
        if not layer.has_pixels or layer.width * layer.height > 4_000_000 or len(layer.issues) > 0:
            return None
        try:
            pixels = stack.decode_layer(layer.index)
        except Exception:
            return None
        h, w = pixels.samples.shape[:2]
        if h <= 0 or w <= 0:
            return None
        sy, sx = max(1, h // 22), max(1, w // 32)
        s = pixels.samples[::sy, ::sx].astype(np.float32) / ((1 << stack.bits) - 1)
        a = pixels.alpha[::sy, ::sx].astype(np.float32) / ((1 << stack.bits) - 1)
        mode = self.doc.color_mode
        if mode == "RGB":
            rgb = s[..., :3]
        elif mode == "CMYK":
            rgb = (1 - s[..., :3]) * (1 - s[..., 3:4])
        elif mode == "WhiteIsZero":
            rgb = np.repeat(1 - s[..., :1], 3, axis=2)
        else:
            rgb = np.repeat(s[..., :1], 3, axis=2)
        sh, sw = rgb.shape[:2]
        yy, xx = np.ogrid[:sh, :sw]
        checker = np.where((xx // 4 + yy // 4) % 2, np.float32(0.38), np.float32(0.50))[..., None]
        comp = np.rint(np.clip(rgb * a[..., None] + checker * (1 - a[..., None]), 0, 1) * 255).astype(np.uint8)
        comp = np.ascontiguousarray(comp)
        img = QImage(comp.data, sw, sh, comp.strides[0], QImage.Format.Format_RGB888).copy()
        icon = QIcon(QPixmap.fromImage(img).scaled(32, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self._layer_thumbnail_cache[key] = icon
        return icon

    def update_layers_panel(self, selected=_KEEP_SELECTION):
        if self.doc and self.doc.layer_stack is None and not self.doc.metadata.get("canvas_layer_reason"):
            self.layers_panel.set_layers(None)
            self.layers_panel.set_edit_reason(None)
            return
        if self.doc and self.doc.metadata.get("canvas_layer_reason"):
            self.layers_panel.set_layers(None)
            self.layers_panel.set_edit_reason(self.doc.metadata["canvas_layer_reason"] + ". Undo canvas expansion to inspect original layers.")
            return
        if self.doc and self.doc.layer_stack:
            state = self.doc.layer_state
            icons = {}
            for layer in self.doc.layer_stack.layers:
                icon = self._layer_thumbnail(self.doc.layer_stack, layer)
                if icon is not None:
                    icons[layer.index] = icon
            self.layers_panel._thumbnails = icons
            self.layers_panel.set_layers(self.doc.layer_stack, state.order, state.visible, selected=selected)

    def layer_selection_changed(self, *_):
        self.set_controls()
        self.refresh()

    def perform_layer_change(self, operation, *args):
        no_stack_ops = ("expand_canvas", "add_svg_layer", "add_drawn_layer", "flatten_layers", "flatten_and_add_svg_layer")
        if not self.edits or (operation not in no_stack_ops and not self.doc.layer_stack) or self.loader or self.saver or self.layer_busy():
            return
        if self.previewer:
            # Finish lazy decoding before asking the backend to use its cache.
            self.previewer.requestInterruption()
            self._pending_layer_change = (operation, args)
            self.set_controls()
            return
        self.layer_editor = LayerEditor(self.edits, operation, args)
        self.layer_editor.changed.connect(self.edits_changed)
        def failed(message):
            self._canvas_overlay = None
            self._save_after_svg = False
            title = ("Could not expand canvas" if operation == "expand_canvas"
                     else "Could not add layer" if operation in ("add_svg_layer", "add_drawn_layer", "flatten_and_add_svg_layer")
                     else "Could not flatten layers" if operation == "flatten_layers"
                     else "Could not change layers")
            QMessageBox.warning(self, title, message)
        self.layer_editor.failed.connect(failed)
        self.layer_editor.finished.connect(self.layer_edit_finished)
        self.layer_editor.start()
        self.set_controls()
        msg = ("Expanding canvas without resampling pixels…" if operation == "expand_canvas"
               else "Adding pixel layer…" if operation in ("add_svg_layer", "add_drawn_layer", "flatten_and_add_svg_layer")
               else "Flattening layers into single editable base layer…" if operation == "flatten_layers"
               else "Updating layer stack and merged channel pixels…")
        self.statusBar().showMessage(msg)

    def flatten_layers_action(self):
        self.perform_layer_change("flatten_layers")

    def layer_visibility_changed(self, index, visible):
        self.perform_layer_change("set_layer_visibility", index, visible)

    def move_layer(self, index, delta):
        self.perform_layer_change("move_layer", index, delta)

    def move_layer_to(self, index, target_position):
        self.perform_layer_change("move_layer_to", index, target_position)

    def move_selected_layer_up(self):
        idx = self.layers_panel.selected_index()
        if idx is not None:
            self.move_layer(idx, -1)

    def move_selected_layer_down(self):
        idx = self.layers_panel.selected_index()
        if idx is not None:
            self.move_layer(idx, 1)

    def show_layer_composite(self):
        self.layers_panel.tree.setCurrentItem(self.layers_panel.tree.topLevelItem(0))

    def layer_edit_finished(self):
        worker, self.layer_editor = self.layer_editor, None
        added_svg = worker.operation in ("add_svg_layer", "flatten_and_add_svg_layer") and worker.succeeded
        added_draw = worker.operation in ("add_drawn_layer", "flatten_layers") and worker.succeeded
        worker.deleteLater()
        if added_svg:
            self.remove_svg()
            self.update_layers_panel(selected=None)
            self.tabs.setCurrentWidget(self.layers_panel)
        if added_draw:
            self.update_layers_panel(selected=None)
            self.tabs.setCurrentWidget(self.layers_panel)
        self.set_controls()
        self.refresh()
        pending = getattr(self, "_canvas_overlay", None)
        self._canvas_overlay = None
        if pending is not None:
            artwork, placement = pending
            if self.vectors_panel.artwork is not artwork:
                self.install_svg(artwork, placement)
            else:
                self.tabs.setCurrentWidget(self.vectors_panel)
            self.statusBar().showMessage("Canvas expanded · Ctrl+Z: undo · Save TIFF copy, then save its alignment job")
        else:
            self.statusBar().showMessage("Layer stack ready · Ctrl+Z: undo · Save TIFF copy to keep changes")
        if added_svg and self._save_after_svg:
            QTimer.singleShot(0, self.continue_svg_save)

    def selected_channel_id(self):
        item = self.channels.currentItem()
        return item.data(0, CHANNEL_ID_ROLE) if item else None

    def remember_channel_preferences(self):
        for row in range(1, self.channels.topLevelItemCount()):
            item = self.channels.topLevelItem(row)
            identity = item.data(0, CHANNEL_ID_ROLE)
            index = item.data(0, Qt.ItemDataRole.UserRole)
            self._channel_preferences[identity] = (
                item.checkState(0) == Qt.CheckState.Checked, self.colors.get(index))

    def rebuild_channels(self, selected_id=None):
        """Keep view choices attached to logical channels rather than sample slots."""
        doc = self.doc
        self.channels.blockSignals(True)
        try:
            self.channels.clear()
            composite = QTreeWidgetItem(["Composite", doc.color_mode])
            composite.setData(0, Qt.ItemDataRole.UserRole, -1)
            self.channels.addTopLevelItem(composite)
            chosen = composite
            colors = {}
            for channel, identity in zip(doc.channels, self.edits.channel_ids):
                default_checked = channel.index < doc.base_count or channel.kind == "Transparency"
                checked, color = self._channel_preferences.get(identity, (default_checked, None))
                if color is not None:
                    colors[channel.index] = color
                item = QTreeWidgetItem([doc.channel_label(channel.index), channel.kind])
                item.setData(0, Qt.ItemDataRole.UserRole, channel.index)
                item.setData(0, CHANNEL_ID_ROLE, identity)
                item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                sequence = doc.spot_sequence(channel.index)
                spot_note = f"Spot sequence {sequence}\n" if sequence is not None else ""
                item.setToolTip(0, f"{spot_note}TIFF name: {channel.name}\nStored sample {channel.index}\n{channel.evidence}")
                item.setToolTip(1, channel.evidence)
                self.channels.addTopLevelItem(item)
                if identity == selected_id:
                    chosen = item
            self.colors = colors
            self.channels.setCurrentItem(chosen)
            self._refresh_thumbnails()
        finally:
            self.channels.blockSignals(False)

    def spot_edit_allowed(self):
        return (self.edits is not None and self.doc.bits in (8, 16) and self.doc.color_mode != "Palette"
                and self.loader is None and self.saver is None and self.previewer is None and not self.layer_busy()
                and not self.layer_mode())

    def selected_spot(self):
        index = self.selected_index()
        return index if self.doc and index is not None and self.doc.channels[index].kind == "Spot" else None

    def show_spot_menu(self, position):
        item = self.channels.itemAt(position)
        if item is not None:
            self.channels.setCurrentItem(item)
        menu = QMenu(self)
        menu.addActions(self.spot_menu.actions())
        menu.exec(self.channels.viewport().mapToGlobal(position))

    def perform_spot_change(self, operation, *args, select_result=False):
        if not self.spot_edit_allowed():
            return False
        try:
            result = getattr(self.edits, operation)(*args)
            if result is False:
                return False
            identity = self.edits.channel_ids[result] if select_result else None
            if select_result and identity != self.selected_channel_id():
                self.invert.blockSignals(True)
                self.invert.setChecked(False)
                self.invert.blockSignals(False)
            self.edits_changed(identity)
            self.statusBar().showMessage("Spot channels changed · Ctrl+Z: undo · Save TIFF copy to keep changes")
            return result
        except Exception as exc:
            QMessageBox.warning(self, "Could not change spot channels", str(exc))
            return False

    def new_spot(self):
        if not self.spot_edit_allowed():
            return
        existing = {channel.name.casefold() for channel in self.doc.channels}
        number = 1
        while f"Spot {number}".casefold() in existing:
            number += 1
        dialog = SpotDialog("New spot channel", f"Spot {number}", note=
                            "Creates an empty mask: white in grayscale means no ink. Paint the new channel to add ink.", parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.perform_spot_change("add_spot", *dialog.values(), select_result=True)

    def duplicate_spot(self):
        index = self.selected_spot()
        if not self.spot_edit_allowed() or index is None:
            return
        channel = self.doc.channels[index]
        dialog = SpotDialog("Duplicate spot channel", channel.name + " copy", channel.color,
                            channel.display.opacity if channel.display else 100,
                            "Copies every native mask pixel from the selected spot channel.", self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, color, solidity = dialog.values()
            self.perform_spot_change("add_spot", name, color if color != channel.color else None,
                                     solidity if channel.display is None or solidity != channel.display.opacity else None,
                                     index, select_result=True)

    def spot_properties(self):
        index = self.selected_spot()
        if not self.spot_edit_allowed() or index is None:
            return
        channel = self.doc.channels[index]
        dialog = SpotDialog("Spot channel properties", channel.name, channel.color,
                            channel.display.opacity if channel.display else 100,
                            "Changes the name and saved preview properties. The mask pixels stay unchanged.", self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, color, solidity = dialog.values()
            self.perform_spot_change("update_spot", index, name, color if color != channel.color else None,
                                     solidity if channel.display is None or solidity != channel.display.opacity else None)

    def delete_spot(self):
        index = self.selected_spot()
        if not self.spot_edit_allowed() or index is None:
            return
        answer = QMessageBox.question(self, "Delete spot channel", f"Delete {self.doc.channel_label(index)} and its mask pixels?\n"
                                      "You can undo this change. The source file stays unchanged.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.perform_spot_change("delete_spot", index)

    def move_spot(self, direction):
        index = self.selected_spot()
        if not self.spot_edit_allowed() or index is None:
            return
        target = self.doc.spot_sequence(index) + direction
        if 1 <= target <= sum(channel.kind == "Spot" for channel in self.doc.channels):
            self.perform_spot_change("move_spot", index, target, select_result=True)

    def display_style_changed(self, index):
        if index == 1:
            self.tool_combo.setCurrentIndex(0)
        self.refresh()

    def drawing_style_changed(self, *_):
        self.view.stroke_width = self.stroke.value()
        self.view.filled = self.fill.isChecked()

    def apply_drawing(self, tool, start, end, text=None):
        if self.edits is None or self.saver is not None or self.loader is not None or self.previewer is not None or self.layer_busy():
            return
        if self.layer_mode():
            if not self.doc or self.doc.orientation != 1 or self.doc.metadata.get("canvas_layer_reason"):
                return
            if tool == "Text" and text is None:
                text, accepted = QInputDialog.getMultiLineText(self, "Add text layer", "Text:")
                if not accepted or not text.strip():
                    return
            try:
                mask = raster_shape(tool, start, end, (self.doc.width, self.doc.height), self.stroke.value(),
                                    self.fill.isChecked(), text or "", self.font_combo.currentFont().family(),
                                    self.text_size.value())
                if mask is None:
                    return
                convert_color(self.doc, self.draw_color)
                existing_names = set()
                if self.doc and self.doc.layer_stack:
                    existing_names = {l.name for l in self.doc.layer_stack.layers}
                num = 1
                while f"{tool} {num}" in existing_names:
                    num += 1
                default_name = f"{tool} {num}"
                name, accepted = QInputDialog.getText(
                    self, f"Add {tool.lower()} layer",
                    f"Layer name\nRendered in {self.doc.color_mode} colour mode.",
                    text=default_name,
                )
                if not accepted or not name.strip():
                    return
                self.perform_layer_change("add_drawn_layer", tool, start, end, self.draw_color,
                                          self.stroke.value(), self.fill.isChecked(), text or "",
                                          self.font_combo.currentFont().family(), self.text_size.value(),
                                          name.strip())
            except Exception as exc:
                QMessageBox.warning(self, "Could not add layer", str(exc))
            return

        index = self.selected_index()
        if index is None:
            return
        if tool == "Text" and text is None:
            text, accepted = QInputDialog.getMultiLineText(self, "Paint text into channel", "Text:")
            if not accepted:
                return
        try:
            mask = raster_shape(tool, start, end, (self.doc.width, self.doc.height), self.stroke.value(),
                                self.fill.isChecked(), text or "", self.font_combo.currentFont().family(),
                                self.text_size.value())
            if mask and self.edits.apply(index, *mask, self.shade.value(), self.invert.isChecked()):
                self.edits_changed()
                self.statusBar().showMessage(f"Painted {tool.lower()} into {self.doc.channel_label(index)} · Ctrl+Z: undo · Save TIFF copy to keep edits")
        except Exception as exc:
            QMessageBox.warning(self, "Could not paint channel", str(exc))

    def edits_changed(self, selected_id=None):
        self._last_tiff_copy = None
        if self.edits._sequence != self._last_edit_sequence:
            self.vectors_panel.discard_redo()
            self._last_edit_sequence = self.edits._sequence
        selected_id = self.selected_channel_id() if selected_id is None else selected_id
        self.remember_channel_preferences()
        old_origin = self.doc.canvas.origin_offset if self.doc.canvas else (0, 0)
        self.doc = self.edits.document
        self.vectors_panel.bind_image(self.edits.state)
        new_origin = self.doc.canvas.origin_offset if self.doc.canvas else (0, 0)
        if self.vectors_panel.artwork is not None:
            dx, dy = self.doc.metadata["dpi"]
            self.vectors_panel.translate_canvas((new_origin[0] - old_origin[0]) * 25.4 / dx,
                                                (new_origin[1] - old_origin[1]) * 25.4 / dy)
            self.view.svg_item.place(self.vectors_panel.placement, (dx, dy))
        self._preview_version += 1
        self.preview_cache.clear()
        self._displayed_preview = None
        self.setWindowModified(self.edits.dirty or self.vectors_panel.dirty)
        self.rebuild_channels(selected_id)
        added_layer = self.layer_editor is not None and self.layer_editor.operation in (
            "add_svg_layer", "add_drawn_layer", "flatten_layers", "flatten_and_add_svg_layer")
        self.update_layers_panel(selected=None if added_layer else _KEEP_SELECTION)
        self.update_dimensions()
        self.set_controls()
        if (self.layer_mode() and self.doc.layer_stack is None and self.doc.metadata.get("has_photoshop_layers")
                and not self.doc.metadata.get("canvas_layer_reason")):
            self.tab_changed()
        else:
            self.refresh()

    def refresh_thumbnails(self):
        self.channels.blockSignals(True)
        try:
            self._refresh_thumbnails()
        finally:
            self.channels.blockSignals(False)

    def _refresh_thumbnails(self):
        for channel in self.doc.channels:
            plane = self.doc.display_samples[::max(1, self.doc.height // 80), ::max(1, self.doc.width // 120), channel.index]
            gray = np.rint(plane.astype(np.float32) / self.doc.maximum * 255).astype(np.uint8)
            if (self.doc.color_mode == "CMYK" and channel.index < self.doc.base_count) or (self.doc.color_mode == "WhiteIsZero" and channel.index == 0):
                gray = 255 - gray
            gray = np.ascontiguousarray(gray)
            image = QImage(gray.data, gray.shape[1], gray.shape[0], gray.strides[0], QImage.Format.Format_Grayscale8).copy()
            self.channels.topLevelItem(channel.index + 1).setIcon(0, QIcon(QPixmap.fromImage(image).scaled(
                40, 24, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)))

    def history_target(self, forward=False):
        if self.tabs.currentWidget() is not self.vectors_panel:
            return self.edits
        candidates = []
        order = self.vectors_panel.history_order(forward)
        if order is not None:
            candidates.append((order, self.vectors_panel))
        edits = self.edits
        if edits and (edits.can_redo if forward else edits.can_undo):
            patch = edits.history[edits.cursor if forward else edits.cursor - 1]
            if isinstance(patch, CanvasPatch):
                candidates.append((patch.order, edits))
        if candidates:
            return (min if forward else max)(candidates, key=lambda pair: pair[0])[1]
        return None

    def move_history(self, forward=False):
        history = self.history_target(forward)
        if history is None or self.loader or self.saver or self.layer_busy():
            return
        if history is self.edits and self.previewer:
            return
        (history.redo if forward else history.undo)()
        if history is self.edits:
            self.edits_changed()

    def undo(self):
        self.move_history()

    def redo(self):
        self.move_history(True)

    def confirm_discard(self):
        if not (self.edits and self.edits.dirty) and not self.vectors_panel.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved edits", "Discard unsaved channel, layer, pixel or SVG alignment edits? The original source file is unchanged.",
                                      QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Discard

    def choose_save(self):
        if (self.edits is None or self.saver is not None or self.loader is not None
                or self.layer_busy() or self._pending_save is not None):
            return
        if self.vectors_panel.artwork is not None:
            panel = self.vectors_panel
            reason = svg_layer_reason(self.doc, panel.artwork, panel.placement)
            choice = SvgSaveDialog(self.doc, self, reason=reason)
            response = choice.exec()
            choice.deleteLater()
            if response == QDialog.DialogCode.Rejected:
                return
            if response == QDialog.DialogCode.Accepted:
                if reason:
                    return
                panel = self.vectors_panel
                self._save_after_svg = True
                self.perform_layer_change("add_svg_layer", panel.artwork, panel.placement, Path(panel.artwork.name).stem)
                return
            if response == 3:
                panel = self.vectors_panel
                self._save_after_svg = True
                self.perform_layer_change("flatten_and_add_svg_layer", panel.artwork, panel.placement, Path(panel.artwork.name).stem)
                return
        dialog = TiffSaveDialog(self.edits.original, self.doc, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        initial = self.doc.path.with_name(self.doc.path.stem + ".edited.tif")
        filename, _ = QFileDialog.getSaveFileName(self, "Save edited TIFF copy", str(initial), "TIFF (*.tif *.tiff)")
        if filename:
            if not Path(filename).suffix:
                filename += ".tif"
            self.save_copy(filename, dialog.options(), overwrite=True)

    def save_copy(self, filename, options=SaveOptions(), overwrite=False, allow_source_change=False):
        if self.edits is None or self.saver is not None or self.loader is not None or self.layer_busy():
            return
        self.tool_combo.setCurrentIndex(0)
        if self.previewer is not None:
            self.previewer.requestInterruption()
            self._pending_save = (filename, options, overwrite, allow_source_change)
            self.set_controls()
            self.statusBar().showMessage("Finishing preview before saving TIFF copy…")
            return
        self._last_save_request = (filename, options, overwrite)
        self.saver = Saver(self.edits.original, self.doc, filename, options, overwrite, allow_source_change)
        self.saver.saved.connect(self.copy_saved)
        self.saver.failed.connect(self.save_failed)
        self.saver.finished.connect(self.save_finished)
        self.set_controls()
        self.statusBar().showMessage("Saving and checking TIFF copy…" if options.verify else "Saving TIFF copy…")
        self.saver.start()

    def copy_saved(self, filename):
        self._last_tiff_copy = Path(filename)
        self.edits.mark_saved()
        self.setWindowModified(self.vectors_panel.dirty)
        self.statusBar().showMessage(f"Saved and verified: {filename} · Original source unchanged")

    def save_failed(self, message):
        self.statusBar().showMessage("TIFF copy was not saved; edits are still in memory")
        if (("changed after opening" in message or "changed while saving" in message)
                and self._last_save_request is not None):
            answer = QMessageBox.question(
                self, "Original file changed on disk",
                message + "\n\nSave your in-memory edits to the new TIFF copy anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Yes:
                request = self._last_save_request
                QTimer.singleShot(0, lambda: self.save_copy(*request, allow_source_change=True))
                return
        QMessageBox.warning(self, "Could not save TIFF copy", message)

    def save_finished(self):
        saver, self.saver = self.saver, None
        if saver:
            saver.deleteLater()
        self.set_controls()

    def selected_index(self) -> int | None:
        item = self.channels.currentItem()
        value = item.data(0, Qt.ItemDataRole.UserRole) if item else -1
        return value if value is not None and value >= 0 else None

    def set_controls(self):
        selected = self.selected_index() if self.doc else None
        busy = self.loader is not None or self.saver is not None or self.layer_busy()
        rendering = self.previewer is not None
        vector_enabled = self.doc is not None and bool(self.doc.metadata.get("dpi")) and not busy
        self.vectors_panel.update_controls(vector_enabled)
        if self.doc and self.doc.metadata.get("dpi"):
            dx, dy = self.doc.metadata["dpi"]
            self.vectors_panel.calibration.setText(f"Image: {self.doc.width * 25.4 / dx:.3f} × {self.doc.height * 25.4 / dy:.3f} mm\nResolution: {dx:g} × {dy:g} dpi")
        else:
            self.vectors_panel.calibration.setText("SVG alignment needs an image with calibrated print resolution (DPI).")
        self.import_svg_action.setEnabled(vector_enabled)
        self.import_svg_layer_action.setEnabled(vector_enabled)
        self.layers_panel.import_svg_button.setEnabled(vector_enabled)
        self.load_job_action.setEnabled(vector_enabled)
        vector_present = vector_enabled and self.vectors_panel.artwork is not None
        self.save_job_action.setEnabled(vector_present)
        self.export_svg_action.setEnabled(vector_present)
        self.fit_svg_canvas_action.setEnabled(vector_present)
        self.remove_svg_action.setEnabled(vector_present)
        reason = (svg_layer_reason(self.doc, self.vectors_panel.artwork, self.vectors_panel.placement)
                  if vector_present else None)
        self.svg_layer_action.setEnabled(vector_present and reason is None)
        self.vectors_panel.layer_button.setEnabled(vector_present and reason is None)
        show_flatten = (vector_present and reason is not None and bool(self.doc.metadata.get("canvas_layer_reason"))
                        and self.doc.orientation == 1 and self.doc.bits in (8, 16)
                        and self.doc.color_mode in ("RGB", "CMYK", "Gray", "WhiteIsZero")
                        and "outside" not in reason.lower() and "orientation" not in reason.lower())
        self.vectors_panel.flatten_button.setVisible(show_flatten)
        self.vectors_panel.flatten_button.setEnabled(show_flatten and not busy)
        for control in (self.svg_layer_action, self.vectors_panel.layer_button):
            control.setToolTip(reason or "Render the SVG into a new Photoshop pixel layer")
        editable = self.doc is not None and self.doc.bits in (8, 16) and self.doc.color_mode != "Palette"
        self.canvas_size_action.setEnabled(editable and not busy)
        spot_editable = editable and not busy and not rendering and not self.layer_mode()
        spot = self.selected_spot()
        sequence = self.doc.spot_sequence(spot) if spot is not None else None
        spot_count = sum(c.kind == "Spot" for c in self.doc.channels) if self.doc else 0
        self.new_spot_action.setEnabled(spot_editable)
        self.duplicate_spot_action.setEnabled(spot_editable and spot is not None)
        self.spot_properties_action.setEnabled(spot_editable and spot is not None)
        self.delete_spot_action.setEnabled(spot_editable and spot is not None)
        self.move_spot_up_action.setEnabled(spot_editable and spot is not None and sequence > 1)
        self.move_spot_down_action.setEnabled(spot_editable and spot is not None and sequence < spot_count)
        self.open_action.setEnabled(not busy and not rendering)
        self.save_action.setEnabled(editable and not busy and self._pending_save is None)
        for forward, action in ((False, self.undo_action), (True, self.redo_action)):
            history = self.history_target(forward)
            available = history and (history.can_redo if forward else history.can_undo)
            action.setEnabled(bool(available and not busy and (not rendering or history is self.vectors_panel)))
        channel_drawing_allowed = (editable and selected is not None and not busy and not rendering
                                   and self.channel_mode())
        layer_drawing_allowed = (editable and not busy and not rendering and self.layer_mode()
                                 and not (self.doc and self.doc.metadata.get("canvas_layer_reason"))
                                 and (self.doc and self.doc.orientation == 1))
        can_draw = channel_drawing_allowed or layer_drawing_allowed
        self.edit_toolbar.setEnabled(can_draw)
        for tool_name, act in self.tool_action_map.items():
            act.setEnabled(tool_name == "Pan" or can_draw)
        self.channels.setEnabled(self.loader is None)
        self.view.drawing_enabled = can_draw

        in_layer_tab = self.layer_mode()
        self.shade_label_action.setVisible(not in_layer_tab)
        self.shade_action.setVisible(not in_layer_tab)
        self.draw_color_label_action.setVisible(in_layer_tab)
        self.draw_color_action.setVisible(in_layer_tab)
        if in_layer_tab:
            self.edit_toolbar_label.setText("  Draw to add a pixel layer")
        else:
            self.edit_toolbar_label.setText(
                "  Select one channel to edit its pixels" if selected is None
                else f"  Editing {self.doc.channel_label(selected)}"
            )

        self.layers_panel.set_busy(busy)
        if self.doc and self.doc.layer_stack:
            stack, state = self.doc.layer_stack, self.doc.layer_state
            reason = stack.composite_reason(state.order, frozenset())
            if self.doc.metadata.get("byte_order") != "IBM PC (little endian)":
                reason = "Saving layer changes in Macintosh-byte-order TIFFs is not implemented."
            self.layers_panel.set_edit_reason(reason)
            index = self.layers_panel.selected_index()
            if not reason and index is not None and stack.layers[index].preview_note:
                self.layers_panel.notice.setText(stack.layers[index].preview_note)
            elif not reason and index is not None and stack.layers[index].vector is not None:
                self.layers_panel.notice.setText("Rendered from solid vector geometry. Saving visibility/order retains the editable Photoshop paths. Edge rasterization may differ from Photoshop; validate a copy before production.")
            elif not reason and index is None:
                note = stack.composite_reason(state.order, state.visible)
                if note:
                    self.layers_panel.notice.setText("Showing saved TIFF composite. Layer-stack rendering unavailable: " + note)
        if self.doc and self.doc.metadata.get("canvas_layer_reason"):
            self.layers_panel.set_edit_reason(self.doc.metadata["canvas_layer_reason"] + ". Undo canvas expansion to inspect original layers.")
        self.flatten_action.setEnabled(self.layers_panel.flatten_button.isEnabled())
        self.move_layer_up_action.setEnabled(self.layers_panel.up_button.isEnabled())
        self.move_layer_down_action.setEnabled(self.layers_panel.down_button.isEnabled())
        self.show_composite_action.setEnabled(bool(self.doc and self.doc.layer_stack and not busy))
        if not can_draw:
            self.tool_combo.setCurrentIndex(0)
            self.view.set_tool("Pan")
        if self.doc:
            self.shade.setMaximum(self.doc.maximum)
        self.style_combo.setEnabled(selected is not None and self.loader is None)
        self.invert.setEnabled(selected is not None and self.loader is None)
        self.color_button.setEnabled(selected is not None and self.loader is None)
        self.overlays.setEnabled(self.doc is not None and selected is None and self.loader is None)
        self.opacity.setEnabled(self.doc is not None and self.loader is None)
        if self.doc and selected is not None:
            c = self.doc.channels[selected]
            text = f"Sample {c.index}: {c.evidence}\n"
            if c.display:
                label = "Solidity" if c.kind == "Spot" else "Saved opacity"
                text += f"{label}: {c.display.opacity}% · colour space {c.display.color_space}\n"
            if c.kind == "Spot":
                text = f"Spot sequence {self.doc.spot_sequence(selected)} · " + text
                text += "Black = ink in grayscale. Overlay is an approximate mask preview."
            elif c.kind == "Unknown":
                text += "Raw grayscale; type and ink polarity are unknown."
            elif self.doc.color_mode == "CMYK" and selected < self.doc.base_count:
                text += "Grayscale shows ink as dark. Pixel inspector reports stored TIFF values."
            else:
                text += "Pixel inspector reports stored values."
            self.channel_info.setText(text)
        else:
            self.channel_info.setText("Tick process channels to change the composite. Tick extra channels "
                                      "and enable overlays to compare masks. Select a row for grayscale.")

    def selection_changed(self, *_):
        self.invert.blockSignals(True)
        self.invert.setChecked(False)
        self.invert.blockSignals(False)
        self.set_controls()
        self.refresh()

    def opacity_changed(self, value: int):
        self.opacity_label.setText(f"{value}%")
        self.refresh()

    def visible_indices(self) -> set[int]:
        return {self.channels.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                for i in range(1, self.channels.topLevelItemCount())
                if self.channels.topLevelItem(i).checkState(0) == Qt.CheckState.Checked}

    def visibility_changed(self, *_):
        if self.selected_index() is None:
            self.refresh()

    def preview_settings(self):
        if self.layer_mode() and self.doc.metadata.get("canvas_layer_reason"):
            return (self._preview_version, 1, "canvas-composite"), dict(selected=None,
                    visible={c.index for c in self.doc.channels if c.index < self.doc.base_count or c.kind == "Transparency"})
        if self.layer_mode() and self.doc.layer_stack:
            index = self.layers_panel.selected_index() if self.layers_panel.isolate_checkbox.isChecked() else None
            stride = self.layer_preview_stride()
            state = self.doc.layer_state
            return (self._preview_version, stride, "layer", index, state), {"layer": index}
        if self.layer_mode() and self.doc.layer_stack is None:
            stride = self.layer_preview_stride() if self.view.fitted and self.doc.width * self.doc.height > 2_000_000 else 1
            return (self._preview_version, stride, "layer-empty-composite"), dict(selected=None,
                    visible={c.index for c in self.doc.channels if c.index < self.doc.base_count or c.kind == "Transparency"})
        settings = dict(selected=self.selected_index(), colored=self.style_combo.currentIndex() == 1,
                        visible=self.visible_indices(), overlays=self.overlays.isChecked(),
                        opacity=self.opacity.value() / 100, invert=self.invert.isChecked(), colors=dict(self.colors))
        stride = 1
        if self.view.fitted and self.doc.width * self.doc.height > 2_000_000 and (
                settings["selected"] is None or settings["colored"]):
            ratio = self.view.viewport().devicePixelRatioF()
            target_width = max(1, self.view.viewport().width() * ratio * 1.5)
            target_height = max(1, self.view.viewport().height() * ratio * 1.5)
            stride = max(1, math.ceil(max(self.doc.width / target_width, self.doc.height / target_height)))
        return (self._preview_version, stride, preview_key(self.doc, **settings)), settings

    def layer_preview_stride(self):
        if not self.view.fitted:
            return 1
        ratio = self.view.viewport().devicePixelRatioF()
        width = max(1, self.view.viewport().width() * ratio * 1.5)
        height = max(1, self.view.viewport().height() * ratio * 1.5)
        return max(1, math.ceil(max(self.doc.width / width, self.doc.height / height)))

    def refresh(self):
        if self.doc is None or self.loader is not None or self.layer_busy():
            return
        if self.layer_mode() and self.doc.layer_stack is None and self.doc.metadata.get("has_photoshop_layers") and not self.doc.metadata.get("canvas_layer_reason"):
            if self.previewer:
                self.previewer.requestInterruption()
            self._requested_preview = self._displayed_preview = self._pending_preview = None
            if self.view.image_item.pixmap().isNull():
                self.view.clear_image(self.doc.width, self.doc.height)
            return
        key, settings = self.preview_settings()
        self._requested_preview = key
        self._pending_preview = None
        if self.previewer is not None and self.previewer.key != key:
            self.previewer.requestInterruption()
        if key == self._displayed_preview:
            return
        cached = self.preview_cache.get(key)
        if cached is not None:
            self.install_preview(key, cached)
            return
        # Native grayscale is cheap enough to prepare directly. Composite and
        # coloured masks for large images run off the UI thread and coalesce.
        if "layer" in settings:
            if settings["layer"] is None and self.doc.layer_stack.composite_reason(
                    self.doc.layer_state.order, self.doc.layer_state.visible):
                # The existing merged TIFF remains the authoritative preview
                # when Photoshop features cannot be synthesized faithfully.
                settings = dict(selected=None, visible={c.index for c in self.doc.channels
                                if c.index < self.doc.base_count or c.kind == "Transparency"})
            if self.previewer is None:
                self.start_preview(key, settings)
            elif self.previewer.key != key or self.previewer.isInterruptionRequested():
                self._pending_preview = key, settings
        elif settings["selected"] is not None and not settings["colored"]:
            self.install_preview(key, grayscale(self.doc, settings["selected"], settings["invert"]))
        elif self.doc.width * self.doc.height > ASYNC_PREVIEW_PIXELS:
            if self.previewer is None:
                self.start_preview(key, settings)
            elif self.previewer.key != key or self.previewer.isInterruptionRequested():
                self._pending_preview = key, settings
        else:
            try:
                self.install_preview(key, render(self.doc, **settings))
            except Exception as exc:
                self.statusBar().showMessage(f"Preview error: {exc}")

    def install_preview(self, key, pixels):
        self.preview_cache.put(key, pixels)
        self._displayed_preview = key
        self.view.set_image(pixels, source_size=(self.doc.width, self.doc.height))

    def start_preview(self, key, settings):
        self.previewer = Previewer(self.doc, key, settings, stride=key[1])
        self.previewer.loaded.connect(self.preview_loaded)
        self.previewer.failed.connect(self.preview_failed)
        self.previewer.finished.connect(self.preview_finished)
        self.set_controls()
        self.statusBar().showMessage("Preparing image preview… Channels, pan and zoom remain available.")
        self.previewer.start()

    def preview_loaded(self, key, pixels):
        if key == self._requested_preview and not self.previewer.isInterruptionRequested():
            self.install_preview(key, pixels)
            self.statusBar().showMessage("Source untouched · Preview ready")

    def preview_failed(self, key, message):
        if key == self._requested_preview:
            if self.layer_mode():
                self.view.clear_image(self.doc.width, self.doc.height)
                self.layers_panel.notice.setText(message)
                self._displayed_preview = None
            self.statusBar().showMessage(f"Preview error: {message}")

    def preview_finished(self):
        worker, self.previewer = self.previewer, None
        worker.deleteLater()
        pending, self._pending_preview = self._pending_preview, None
        pending_save, self._pending_save = self._pending_save, None
        self.set_controls()
        operation = getattr(self, "_pending_layer_change", None)
        self._pending_layer_change = None
        if self._close_after_preview:
            self._close_after_preview = False
            self.close()
        elif operation is not None:
            self._pending_preview = None
            if pending_save is not None:
                self._pending_save = pending_save
            self.perform_layer_change(operation[0], *operation[1])
        elif pending_save is not None:
            self.save_copy(*pending_save)
        elif pending is not None and pending[0] == self._requested_preview:
            self.start_preview(*pending)
        else:
            if self._requested_preview == self._displayed_preview:
                self.statusBar().showMessage("Source untouched · Preview ready")

    def choose_color(self):
        index = self.selected_index()
        if self.doc is None or index is None:
            return
        initial = self.colors.get(index, self.doc.channels[index].color)
        chosen = QColorDialog.getColor(QColor(*initial), self, "Display colour (source unchanged)")
        if chosen.isValid():
            self.colors[index] = (chosen.red(), chosen.green(), chosen.blue())
            self.refresh()

    def inspect_pixel(self, x: int, y: int):
        if not self.doc or not (0 <= x < self.doc.width and 0 <= y < self.doc.height):
            return
        if self.layer_mode():
            index = self.layers_panel.selected_index()
            label = self.doc.layer_stack.layers[index].name if self.doc.layer_stack and index is not None else "Layer stack"
            self.statusBar().showMessage(f"{label} · Display pixel ({x}, {y}) · Layer preview")
            return
        index = self.selected_index()
        if index is not None:
            value = int(self.doc.display_samples[y, x, index])
            name = self.doc.channel_label(index)
            text = f"{name}: {value} / {self.doc.maximum}"
            if self.doc.channels[index].kind == "Spot":
                text += f" · ink {(1 - value / self.doc.maximum) * 100:.1f}% (assumed polarity)"
        else:
            text = " · ".join(f"{c.name}: {int(self.doc.display_samples[y, x, c.index])}"
                              for c in self.doc.channels[:self.doc.base_count])
        self.statusBar().showMessage(f"Display pixel ({x}, {y}) · stored values · {text}")

    def show_details(self):
        if not self.doc:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("File details — diagnostic inventory")
        dialog.resize(720, 600)
        layout = QVBoxLayout(dialog)
        editor = QTextEdit()
        editor.setReadOnly(True)
        editor.setPlainText(json.dumps(self.doc.report(), indent=2, ensure_ascii=False))
        layout.addWidget(editor)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    @staticmethod
    def application_location():
        return Path(sys.executable).resolve() if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]

    def about_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("About TIFview")
        layout = QVBoxLayout(dialog)
        title = QLabel(f"TIFview {__version__}")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(title)
        layout.addWidget(QLabel("Printing image, channel and layer viewer with pixel editing"))
        layout.addWidget(QLabel("Running executable" if getattr(sys, "frozen", False) else "Source folder"))
        location = QLineEdit(str(self.application_location()))
        location.setReadOnly(True)
        location.setToolTip(location.text())
        layout.addWidget(location)
        hint = QLabel("This location identifies the copy you are currently running.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(640, 220)
        return dialog

    def show_about(self):
        dialog = self.about_dialog()
        dialog.exec()
        dialog.deleteLater()

    def dragEnterEvent(self, event):
        if _local_file_urls(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if _local_file_urls(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = _local_file_urls(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.handle_dropped_files(paths)
        else:
            event.ignore()

    def handle_dropped_files(self, paths: list[str]):
        if not paths:
            return
        path = paths[0]
        lower = path.lower()
        if lower.endswith(".svg"):
            if self.doc is None:
                QMessageBox.warning(self, "Open an image first",
                                    "Open a TIFF or raster image before dropping an SVG overlay onto it.")
                return
            if self.loader is not None or self.saver is not None or self.layer_busy():
                return
            try:
                self.offer_svg_canvas(SvgArtwork.read(path))
            except Exception as exc:
                QMessageBox.warning(self, "Could not import SVG", str(exc))
            return
        if lower.endswith(".tifview.json"):
            if self.doc is None:
                QMessageBox.warning(self, "Open an image first",
                                    "Open the associated image before dropping an alignment job onto it.")
                return
            if self.loader is not None or self.saver is not None or self.layer_busy():
                return
            try:
                artwork, placement = load_job(path, self.doc)
                self.install_svg(artwork, placement, dirty=False)
                self.statusBar().showMessage("Loaded alignment job · Original image unchanged")
            except Exception as exc:
                QMessageBox.warning(self, "Could not open alignment job", str(exc))
            return
        self.open_path(path)

    def closeEvent(self, event):
        # A decoder cannot safely be terminated midway through a codec operation.
        if (self.loader is not None and self.loader.isRunning()) or (self.saver is not None and self.saver.isRunning()) or self.layer_busy() or self._pending_save is not None:
            self.statusBar().showMessage("Please wait for the image read/save to finish before closing.")
            event.ignore()
        elif self.previewer is not None:
            self.previewer.requestInterruption()
            self._pending_preview = None
            self._close_after_preview = True
            event.ignore()
        elif not self.confirm_discard():
            event.ignore()
        else:
            self._save_after_svg = False
            self._pending_save = None
            event.accept()


def configure_application(app: QApplication):
    app.setApplicationName("TIFview")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#2b2b2b"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#e8e8e8"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#232323"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#2f2f2f"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#383838"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#f0f0f0"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#e8e8e8"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#383838"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#e8e8e8"))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#3d7cc9"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#7a7a7a"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#7a7a7a"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#7a7a7a"))
    app.setPalette(palette)
    # The offscreen Qt platform on Windows has no system font discovery.
    # Loading a real font also makes reproducible UI previews readable.
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
    if font_path.exists():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 10))
    app.setStyleSheet(
        "QWidget { font-size: 12px; color: #e8e8e8; }"
        "QMainWindow, QDialog { background: #2b2b2b; }"
        "QMenuBar { background: #252525; border-bottom: 1px solid #3c3c3c; }"
        "QMenuBar::item:selected, QMenu::item:selected { background: #3d7cc9; color: #ffffff; }"
        "QMenu { background: #2d2d2d; border: 1px solid #454545; }"
        "QToolBar { background: #323232; border: 1px solid #424242; spacing: 5px; padding: 4px; }"
        "QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 4px 7px; }"
        "QToolButton:hover { background: #464646; border-color: #555555; }"
        "QToolButton:checked { background: #3d7cc9; border-color: #5a96df; color: #ffffff; }"
        "QToolButton:disabled { color: #7a7a7a; }"
        "QTabWidget::pane { border: 1px solid #454545; top: -1px; background: #2b2b2b; }"
        "QTabBar::tab { background: #343434; border: 1px solid #454545; padding: 5px 11px; margin-right: 2px; }"
        "QTabBar::tab:selected { background: #2b2b2b; border-bottom-color: #2b2b2b; color: #ffffff; font-weight: 600; }"
        "QTreeWidget, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit {"
        "  background: #232323; border: 1px solid #454545; border-radius: 3px; padding: 2px 4px; }"
        "QHeaderView::section { background: #333333; border: 1px solid #454545; padding: 3px 6px; }"
        "QPushButton { background: #3b3b3b; border: 1px solid #525252; border-radius: 3px; padding: 4px 10px; }"
        "QPushButton:hover { background: #484848; }"
        "QPushButton:disabled { background: #2e2e2e; color: #7a7a7a; border-color: #3a3a3a; }"
        "QTreeWidget::item { padding: 3px 2px; }"
    )


def launch(path: str | None = None) -> int:
    app = QApplication.instance() or QApplication([])
    configure_application(app)
    window = ViewerWindow(path)
    window.show()
    return app.exec()
