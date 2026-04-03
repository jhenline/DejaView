from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QIcon, QPalette, QPixmap
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from send2trash import send2trash

from dejaview.engine import DuplicateGroup, DuplicateKind, collect_duplicate_groups
from dejaview.scanner import register_heif_opener


def _human_file_size(num_bytes: int) -> str:
    if num_bytes < 0:
        return "—"
    n = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(n)} {unit}"
            return f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1024.0
    return f"{int(num_bytes)} B"


def _image_metadata_lines(path: Path) -> tuple[str, str]:
    """Returns (file_size_str, resolution_str); use '—' when unknown."""
    register_heif_opener()

    size_s = "—"
    try:
        size_s = _human_file_size(path.stat().st_size)
    except OSError:
        pass

    res_s = "—"
    try:
        with Image.open(path) as img:
            img.load()
            w, h = img.size
            res_s = f"{w} × {h} px"
            mode = img.mode
            if mode and mode != "RGB":
                res_s = f"{res_s} ({mode})"
    except Exception:
        pm = QPixmap(str(path))
        if not pm.isNull():
            res_s = f"{pm.width()} × {pm.height()} px"

    return size_s, res_s


def _make_meta_label(size_s: str, res_s: str) -> QLabel:
    """Shown directly above the Keep button; theme-safe colors."""
    text = f"File size: {size_s}\nDimensions: {res_s}"
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    lbl.setMinimumHeight(32)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setForegroundRole(QPalette.ColorRole.Text)
    f = lbl.font()
    base = f.pointSize()
    if base > 0:
        f.setPointSize(max(base - 3, 9))
    else:
        f.setPixelSize(11)
    f.setBold(False)
    lbl.setFont(f)
    return lbl


def _thumb_icon_button(
    parent: QWidget,
    tooltip: str,
    standard_pixmap: QStyle.StandardPixmap,
    theme_name: str,
) -> QToolButton:
    btn = QToolButton(parent)
    icon = QIcon.fromTheme(theme_name)
    if icon.isNull():
        icon = parent.style().standardIcon(standard_pixmap)
    btn.setIcon(icon)
    btn.setToolTip(tooltip)
    btn.setAutoRaise(True)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    btn.setFixedSize(26, 26)
    btn.setStyleSheet("QToolButton { border: none; padding: 2px; }")
    return btn


def _status_bar_divider() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.VLine)
    line.setFrameShadow(QFrame.Shadow.Sunken)
    line.setFixedWidth(1)
    line.setMaximumHeight(22)
    return line


def _make_info_button(parent: QWidget, tooltip: str) -> QToolButton:
    btn = QToolButton(parent)
    btn.setIcon(parent.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation))
    btn.setToolTip(tooltip)
    btn.setAutoRaise(True)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    btn.setFixedSize(22, 22)
    btn.setStyleSheet("QToolButton { border: none; padding: 0px; }")
    return btn


FULL_PREVIEW_MAX_EDGE_PX = 8192


class ClickableLabel(QLabel):
    """Thumbnail preview; click to select that image for the large viewer."""

    clicked = pyqtSignal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class GroupReviewView(QScrollArea):
    """Large preview with ← / → / Space keyboard navigation."""

    navigate_prev = pyqtSignal()
    navigate_next = pyqtSignal()
    keep_current = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._label = QLabel()
        self._label.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter
        )
        self.setWidget(self._label)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(280)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

    def clear_view(self) -> None:
        self._label.clear()
        self._label.setText("")
        self._label.resize(320, 200)

    def set_image_path(self, path: Path) -> str:
        """
        Load image at full pixel dimensions when practical; very large images are
        scaled so the UI stays responsive. Returns a short status line for above the viewer.
        """
        pm = QPixmap(str(path))
        if pm.isNull():
            self._label.clear()
            self._label.setText("Could not load image")
            self._label.adjustSize()
            return ""

        ow, oh = pm.width(), pm.height()
        max_edge = FULL_PREVIEW_MAX_EDGE_PX
        if ow > max_edge or oh > max_edge:
            scaled = pm.scaled(
                max_edge,
                max_edge,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._label.setPixmap(scaled)
            self._label.resize(scaled.size())
            return (
                f"Preview scaled (max edge {max_edge}px). "
                f"File is {ow} × {oh} px — scroll to see the whole preview."
            )

        self._label.setPixmap(pm)
        self._label.resize(pm.size())
        return f"Full size {ow} × {oh} px — scroll if larger than the viewer."

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.navigate_prev.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Right:
            self.navigate_next.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Space:
            self.keep_current.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ScanWorker(QObject):
    finished = pyqtSignal(list)
    error = pyqtSignal(str)
    progress = pyqtSignal(str, int, int)

    def __init__(self, root: Path, max_hamming: int) -> None:
        super().__init__()
        self._root = root
        self._max_hamming = max_hamming

    def run(self) -> None:
        try:

            def cb(label: str, cur: int, total: int) -> None:
                self.progress.emit(label, cur, total)

            groups = collect_duplicate_groups(
                self._root, max_hamming=self._max_hamming, progress=cb
            )
            self.finished.emit(groups)
        except Exception as e:
            self.error.emit(str(e))


class MainWindow(QWidget):
    THUMB_MAX_W = 220
    THUMB_MAX_H = 200

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("DejaView")
        self.resize(1200, 880)

        self._groups: list[DuplicateGroup] = []
        self._group_index = 0
        self._focus_index = 0
        self._keeper: Path | None = None
        self._thread: QThread | None = None
        self._worker: ScanWorker | None = None
        self._image_widgets: list[tuple[Path, QLabel, QPushButton]] = []
        self._thumb_boxes: list[QGroupBox] = []

        self._folder_edit = QLineEdit()
        self._folder_edit.setPlaceholderText("Choose a folder…")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._pick_folder)

        self._scan_btn = QPushButton("Scan")
        self._scan_btn.clicked.connect(self._start_scan)

        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("Root folder:"), 0)
        folder_row.addWidget(self._folder_edit, 1)
        folder_row.addWidget(browse, 0)
        folder_row.addWidget(self._scan_btn, 0)

        self._thumb_strip_min_height_spin = QSpinBox()
        self._thumb_strip_min_height_spin.setRange(200, 900)
        self._thumb_strip_min_height_spin.setValue(250)
        self._thumb_strip_min_height_spin.setSuffix(" px")
        self._thumb_strip_min_height_spin.setToolTip(
            "Minimum height of the thumbnail strip (file size, dimensions, Keep button). "
            "Drag the divider above the strip to give more or less space to the main preview."
        )
        self._thumb_strip_min_height_spin.valueChanged.connect(
            self._on_thumb_strip_min_height_changed
        )

        settings_row = QHBoxLayout()
        settings_row.addWidget(QLabel("View — thumbnail strip min. height:"))
        settings_row.addWidget(self._thumb_strip_min_height_spin)
        settings_row.addStretch(1)

        self._hamming_spin = QSpinBox()
        self._hamming_spin.setRange(0, 32)
        self._hamming_spin.setValue(8)

        similar_tip = (
            "Similar (non-identical) matches use a perceptual hash (pHash): a small fingerprint of how "
            "the image looks, mostly stable across resizing and re-saving.\n\n"
            "Exact duplicates (same file bytes or same pixels) are always found separately and do not "
            "depend on this setting.\n\n"
            "Perceptual matching can miss heavily edited or cropped images and may occasionally pair "
            "unrelated photos that look alike. Use the second ⓘ (Hamming threshold) to tune how strict "
            "similar matching is."
        )
        btn_similar_info = _make_info_button(self, similar_tip)

        threshold_tip = (
            f"Allowed range: 0–32 (default {self._hamming_spin.value()}).\n\n"
            "The scan compares perceptual hashes; two images are grouped as “similar” when their "
            "Hamming distance is less than or equal to this number.\n\n"
            "Higher values allow more visual difference, so you usually get more matches, including "
            "more unrelated images by mistake. Lower values are stricter and return fewer matches."
        )
        btn_threshold_info = _make_info_button(self, threshold_tip)

        self._progress_label = QLabel("")
        self._progress_label.setWordWrap(False)
        self._progress_label.setMinimumWidth(120)

        self._group_status_label = QLabel("")
        self._group_status_label.setWordWrap(False)
        self._group_status_label.setMinimumWidth(160)

        self._fullsize_note = QLabel("")
        self._fullsize_note.setWordWrap(False)
        self._fullsize_note.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        self._fullsize_note.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        fn_f = self._fullsize_note.font()
        if fn_f.pointSize() > 0:
            fn_f.setPointSize(max(fn_f.pointSize() - 1, 10))
        self._fullsize_note.setFont(fn_f)
        self._fullsize_note.setForegroundRole(QPalette.ColorRole.Text)

        keyboard_tip = (
            "Large preview keyboard shortcuts:\n"
            "• ← / → — previous or next image in this group (wraps)\n"
            "• Space — toggles “keep” for the focused image (on, then off)\n\n"
            "Click the large preview or a thumbnail first if keys do not respond "
            "(another control may have focus)."
        )
        self._keyboard_info_btn = _make_info_button(self, keyboard_tip)

        status_strip = QHBoxLayout()
        status_strip.setSpacing(10)
        status_strip.addWidget(QLabel("Threshold (Hamming):"))
        status_strip.addWidget(btn_similar_info)
        status_strip.addWidget(btn_threshold_info)
        status_strip.addWidget(self._hamming_spin)
        status_strip.addWidget(_status_bar_divider())
        status_strip.addWidget(self._progress_label)
        status_strip.addWidget(_status_bar_divider())
        status_strip.addWidget(self._group_status_label)
        status_strip.addWidget(_status_bar_divider())
        status_strip.addWidget(self._fullsize_note, 1)
        status_strip.addWidget(self._keyboard_info_btn)

        self._progress_bar = QWidget()
        self._progress_bar.setMaximumHeight(4)
        self._progress_bar.setStyleSheet("background: #888; border-radius: 2px;")
        self._progress_bar.hide()

        top = QVBoxLayout()
        top.addLayout(folder_row)
        top.addLayout(settings_row)
        top.addLayout(status_strip)
        top.addWidget(self._progress_bar)

        self._review_view = GroupReviewView()
        self._review_view.navigate_prev.connect(lambda: self._nav_focus_delta(-1))
        self._review_view.navigate_next.connect(lambda: self._nav_focus_delta(1))
        self._review_view.keep_current.connect(self._keep_focused_image)

        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll.setViewportMargins(0, 0, 0, 0)
        self._tiles_host = QWidget()
        self._tiles_layout = QHBoxLayout(self._tiles_host)
        self._tiles_layout.setContentsMargins(0, 0, 0, 0)
        self._tiles_layout.setSpacing(8)
        self._tiles_layout.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self._scroll.setWidget(self._tiles_host)
        self._scroll.setMinimumHeight(self._thumb_strip_min_height_spin.value())
        self._scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._thumb_strip_title = QLabel("Thumbnails & actions:")
        self._thumb_panel = QWidget()
        thumb_panel_layout = QVBoxLayout(self._thumb_panel)
        thumb_panel_layout.setContentsMargins(0, 0, 0, 0)
        thumb_panel_layout.setSpacing(0)
        self._thumb_strip_title.setContentsMargins(0, 0, 0, 0)
        thumb_panel_layout.addWidget(self._thumb_strip_title)
        thumb_panel_layout.addWidget(self._scroll, 1)

        self._preview_thumb_splitter = QSplitter(Qt.Orientation.Vertical)
        self._preview_thumb_splitter.setChildrenCollapsible(False)
        self._preview_thumb_splitter.addWidget(self._review_view)
        self._preview_thumb_splitter.addWidget(self._thumb_panel)
        self._preview_thumb_splitter.setStretchFactor(0, 5)
        self._preview_thumb_splitter.setStretchFactor(1, 1)
        self._preview_thumb_splitter.setSizes([560, 440])

        nav = QHBoxLayout()
        self._prev_btn = QPushButton("Previous")
        self._prev_btn.clicked.connect(lambda: self._step_group(-1))
        self._next_btn = QPushButton("Next")
        self._next_btn.clicked.connect(lambda: self._step_group(1))
        self._trash_btn = QPushButton("Move others to Trash…")
        self._trash_btn.clicked.connect(self._move_others_to_trash)
        nav.addWidget(self._prev_btn)
        nav.addWidget(self._next_btn)
        nav.addStretch(1)
        nav.addWidget(self._trash_btn)

        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(self._preview_thumb_splitter, 5)
        layout.addLayout(nav)

        self._review_view.clear_view()
        self._preview_thumb_splitter.setVisible(False)

        self._update_nav_state()

    def _on_thumb_strip_min_height_changed(self, value: int) -> None:
        self._scroll.setMinimumHeight(value)

    def _pick_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select root folder")
        if d:
            self._folder_edit.setText(d)

    def _start_scan(self) -> None:
        root = Path(self._folder_edit.text().strip())
        if not root.is_dir():
            QMessageBox.warning(self, "Scan", "Please choose a valid folder.")
            return
        self._scan_btn.setEnabled(False)
        self._progress_label.setText("Scanning…")
        self._progress_bar.show()
        self._groups.clear()
        self._group_index = 0
        self._keeper = None
        self._clear_tiles()
        self._group_status_label.setText("")
        self._fullsize_note.clear()
        self._review_view.clear_view()
        self._preview_thumb_splitter.setVisible(False)

        self._thread = QThread()
        self._worker = ScanWorker(root, self._hamming_spin.value())
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_scan_done)
        self._worker.error.connect(self._on_scan_error)
        self._worker.progress.connect(self._on_scan_progress)
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.error.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def _on_scan_progress(self, label: str, cur: int, total: int) -> None:
        self._progress_label.setText(label)
        if total <= 0:
            return
        pct = int(100 * cur / total)
        self._progress_bar.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 #0a84ff, stop:{pct/100.0} #0a84ff, stop:{pct/100.0+.001} #444, stop:1 #444);"
            "min-height: 6px; border-radius: 3px;"
        )

    def _on_scan_done(self, groups: list) -> None:
        self._groups = groups
        self._group_index = 0
        self._keeper = None
        self._scan_btn.setEnabled(True)
        self._progress_label.setText(
            f"Done — {len(self._groups)} duplicate group(s)." if self._groups else "Done — no duplicates found."
        )
        self._progress_bar.hide()
        self._render_current_group()
        self._update_nav_state()

    def _on_scan_error(self, message: str) -> None:
        self._scan_btn.setEnabled(True)
        self._progress_label.setText("Scan failed.")
        self._progress_bar.hide()
        QMessageBox.critical(self, "Scan error", message)
        self._update_nav_state()

    def _kind_display(self, k: DuplicateKind) -> str:
        return {
            DuplicateKind.EXACT_BYTES: "Exact duplicate (same file bytes)",
            DuplicateKind.EXACT_PIXELS: "Exact duplicate (same pixels, different file)",
            DuplicateKind.SIMILAR: "Similar (perceptual hash)",
        }[k]

    def _clear_tiles(self) -> None:
        while self._tiles_layout.count():
            item = self._tiles_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._image_widgets.clear()
        self._thumb_boxes.clear()

    def _nav_focus_delta(self, delta: int) -> None:
        if not self._groups:
            return
        paths = self._groups[self._group_index].paths
        n = len(paths)
        if n == 0:
            return
        self._focus_index = (self._focus_index + delta) % n
        self._refresh_full_preview()
        self._update_thumb_focus_style()

    def _set_focus_index(self, idx: int) -> None:
        if not self._groups:
            return
        paths = self._groups[self._group_index].paths
        n = len(paths)
        if n == 0:
            return
        self._focus_index = idx % n
        self._refresh_full_preview()
        self._update_thumb_focus_style()
        self._review_view.setFocus()

    def _on_thumb_clicked(self, idx: int) -> None:
        self._set_focus_index(idx)

    def _refresh_full_preview(self) -> None:
        if not self._groups:
            self._review_view.clear_view()
            self._fullsize_note.setText("")
            return
        paths = self._groups[self._group_index].paths
        if not paths:
            self._review_view.clear_view()
            self._fullsize_note.setText("")
            return
        idx = min(self._focus_index, len(paths) - 1)
        self._focus_index = idx
        path = paths[idx]
        note = self._review_view.set_image_path(path)
        self._fullsize_note.setText(note)

    def _update_thumb_focus_style(self) -> None:
        for i, box in enumerate(self._thumb_boxes):
            if i == self._focus_index:
                box.setStyleSheet(
                    "QGroupBox { font-weight: bold; border: 2px solid palette(highlight); "
                    "margin-top: 4px; padding-top: 2px; padding-bottom: 2px; }"
                )
            else:
                box.setStyleSheet(
                    "QGroupBox { border: 1px solid palette(mid); "
                    "margin-top: 4px; padding-top: 2px; padding-bottom: 2px; }"
                )

    def _keep_focused_image(self) -> None:
        if not self._groups:
            return
        paths = self._groups[self._group_index].paths
        if not paths:
            return
        focused = paths[self._focus_index]
        if (
            self._keeper is not None
            and self._keeper.resolve() == focused.resolve()
        ):
            self._clear_keeper()
        else:
            self._apply_keeper(focused)

    def _clear_keeper(self) -> None:
        self._keeper = None
        for _p, _img, btn in self._image_widgets:
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
        self._update_nav_state()

    def _apply_keeper(self, path: Path) -> None:
        self._keeper = path
        for p, _img, btn in self._image_widgets:
            btn.blockSignals(True)
            btn.setChecked(p.resolve() == path.resolve())
            btn.blockSignals(False)
        self._update_nav_state()

    def _sync_focus_to_path(self, path: Path) -> None:
        if not self._groups:
            return
        paths = self._groups[self._group_index].paths
        for i, p in enumerate(paths):
            if p.resolve() == path.resolve():
                self._focus_index = i
                self._refresh_full_preview()
                self._update_thumb_focus_style()
                break

    def _render_current_group(self) -> None:
        self._clear_tiles()
        if not self._groups:
            self._group_status_label.setText("No duplicate groups.")
            self._fullsize_note.clear()
            self._review_view.clear_view()
            self._preview_thumb_splitter.setVisible(False)
            return

        self._preview_thumb_splitter.setVisible(True)
        self._review_view.setVisible(True)
        self._thumb_panel.setVisible(True)

        g = self._groups[self._group_index]
        self._group_status_label.setText(
            f"{self._kind_display(g.kind)} · "
            f"Group {self._group_index + 1} / {len(self._groups)} ({len(g.paths)} files)"
        )

        self._focus_index = 0
        if self._keeper is not None:
            for i, p in enumerate(g.paths):
                if p.resolve() == self._keeper.resolve():
                    self._focus_index = i
                    break

        if sys.platform == "darwin":
            reveal_tip = "Reveal in Finder (select this file)"
        elif sys.platform == "win32":
            reveal_tip = "Show in File Explorer (select this file)"
        else:
            reveal_tip = "Open containing folder in file manager"

        for i, path in enumerate(g.paths):
            box = QGroupBox()
            box.setFlat(True)
            box.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            v = QVBoxLayout(box)
            v.setContentsMargins(4, 2, 4, 4)
            v.setSpacing(4)
            self._thumb_boxes.append(box)

            img_label = ClickableLabel()
            img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_label.setMinimumSize(160, 120)
            img_label.clicked.connect(lambda idx=i: self._on_thumb_clicked(idx))
            pm = QPixmap(str(path))
            if not pm.isNull():
                pm = pm.scaled(
                    self.THUMB_MAX_W,
                    self.THUMB_MAX_H,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                img_label.setPixmap(pm)
            else:
                img_label.setText("(Could not load preview)")

            actions_row = QHBoxLayout()
            actions_row.setSpacing(4)
            btn_copy = _thumb_icon_button(
                box,
                "Copy image path to clipboard",
                QStyle.StandardPixmap.SP_FileLinkIcon,
                "edit-copy",
            )
            btn_copy.clicked.connect(
                lambda *args, p=path: self._copy_image_path_to_clipboard(p)
            )
            btn_finder = _thumb_icon_button(
                box,
                reveal_tip,
                QStyle.StandardPixmap.SP_DirOpenIcon,
                "folder-open",
            )
            btn_finder.clicked.connect(
                lambda *args, p=path: self._reveal_image_in_folder(p)
            )
            actions_row.addWidget(btn_copy)
            actions_row.addWidget(btn_finder)
            actions_row.addStretch(1)

            size_s, res_s = _image_metadata_lines(path.resolve())
            meta_label = _make_meta_label(size_s, res_s)
            meta_label.setMaximumWidth(self.THUMB_MAX_W)

            keep_btn = QPushButton("Keep this")
            keep_btn.setCheckable(True)
            keep_btn.clicked.connect(lambda checked, p=path: self._select_keeper(p, checked))

            if self._keeper == path:
                keep_btn.setChecked(True)
            else:
                keep_btn.setChecked(False)

            v.addWidget(img_label)
            v.addLayout(actions_row)
            v.addWidget(meta_label)
            v.addWidget(keep_btn)
            self._tiles_layout.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
            self._image_widgets.append((path, img_label, keep_btn))

        self._refresh_full_preview()
        self._update_thumb_focus_style()
        QTimer.singleShot(0, self._review_view.setFocus)

    def _copy_image_path_to_clipboard(self, path: Path) -> None:
        resolved = str(path.resolve())
        QGuiApplication.clipboard().setText(resolved)

    def _reveal_image_in_folder(self, path: Path) -> None:
        resolved = path.resolve()
        if not resolved.exists():
            QMessageBox.warning(
                self,
                "File not found",
                f"The file no longer exists:\n{resolved}",
            )
            return
        try:
            if sys.platform == "darwin":
                subprocess.run(
                    ["open", "-R", str(resolved)],
                    check=False,
                    capture_output=True,
                )
            elif sys.platform == "win32":
                subprocess.run(
                    ["explorer", f"/select,{resolved}"],
                    check=False,
                    capture_output=True,
                )
            else:
                subprocess.run(
                    ["xdg-open", str(resolved.parent)],
                    check=False,
                    capture_output=True,
                )
        except OSError as e:
            QMessageBox.warning(
                self,
                "Could not open folder",
                str(e),
            )

    def _select_keeper(self, path: Path, checked: bool) -> None:
        if checked:
            self._apply_keeper(path)
            self._sync_focus_to_path(path)
        else:
            if self._keeper is not None and self._keeper.resolve() == path.resolve():
                self._keeper = None
            self._update_nav_state()

    def _step_group(self, delta: int) -> None:
        if not self._groups:
            return
        n = len(self._groups)
        self._group_index = (self._group_index + delta) % n
        self._keeper = None
        self._render_current_group()
        self._update_nav_state()

    def _update_nav_state(self) -> None:
        has_groups = bool(self._groups)
        self._prev_btn.setEnabled(has_groups)
        self._next_btn.setEnabled(has_groups)
        self._trash_btn.setEnabled(
            has_groups and self._keeper is not None and len(self._groups[self._group_index].paths) > 1
        )

    def _move_others_to_trash(self) -> None:
        if not self._groups or self._keeper is None:
            return
        g = self._groups[self._group_index]
        victims = [p for p in g.paths if p.resolve() != self._keeper.resolve()]
        if not victims:
            return

        dlg = QMessageBox(self)
        dlg.setWindowTitle("Move to Trash")
        dlg.setText(
            f"Move {len(victims)} file(s) to Trash?\n(Keeper: {self._keeper})"
        )
        dlg.setInformativeText("You can restore them from Trash if needed.")
        dlg.setIcon(QMessageBox.Icon.Warning)
        dlg.setStandardButtons(
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes
        )
        dlg.button(QMessageBox.StandardButton.Yes).setText("Move to Trash")
        if dlg.exec() != QMessageBox.StandardButton.Yes:
            return

        errors: list[str] = []
        for p in victims:
            try:
                send2trash(str(p))
            except OSError as e:
                errors.append(f"{p}: {e}")

        if errors:
            QMessageBox.warning(
                self,
                "Some files failed",
                "\n".join(errors[:10]) + ("\n…" if len(errors) > 10 else ""),
            )

        self._groups.pop(self._group_index)
        if self._group_index >= len(self._groups):
            self._group_index = max(0, len(self._groups) - 1)
        self._keeper = None
        self._render_current_group()
        self._update_nav_state()
