from __future__ import annotations

import functools

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.ui.components import AYHBoxLayout, AYLabel
from ayon_core.ui.style_types import get_ayon_style


class _ClickablePart(AYLabel):
    """Part of the path highlighted on hover, elided if it does not fit."""

    clicked = QtCore.Signal()

    def __init__(self, text: str, parent: QtWidgets.QWidget, **kwargs):
        super().__init__(
            text,
            parent=parent,
            elide_mode=QtCore.Qt.ElideRight,
            **kwargs
        )
        palette = get_ayon_style().model.palette()
        self._hover_bg_color = QtGui.QColor(
            palette["--md-sys-color-surface-container-highest-dark"]
        )
        self._hover_text_color = palette["--md-sys-color-on-surface-dark"]
        self._mouse_pressed = False
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def minimumSizeHint(self) -> QtCore.QSize:
        # Layout takes the same width from each part, short parts would
        #   disappear without the minimum
        hint = self.sizeHint()
        margins = self.contentsMargins()
        width = 6 * self.fontMetrics().averageCharWidth()
        width += margins.left() + margins.right()
        return QtCore.QSize(min(width, hint.width()), hint.height())

    def enterEvent(self, event: QtCore.QEvent) -> None:
        super().enterEvent(event)
        self.set_text_color(self._hover_text_color)

    def leaveEvent(self, event: QtCore.QEvent) -> None:
        super().leaveEvent(event)
        self.set_text_color("")

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.LeftButton:
            self._mouse_pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        mouse_pressed, self._mouse_pressed = self._mouse_pressed, False
        if mouse_pressed and self.rect().contains(event.pos()):
            self.clicked.emit()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        if self.underMouse():
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(self._hover_bg_color)
            painter.drawRoundedRect(self.rect(), 4, 4)
            painter.end()
        super().paintEvent(event)


class ContextBreadcrumb(QtWidgets.QWidget):
    """Context title shown as path, the last item is highlighted.

    Args:
        parent (QtWidgets.QWidget): Parent widget.
        clickable (bool): Folders and task can be clicked. The first part
            of the title must be a project name, which is not clickable.

    """
    folder_clicked = QtCore.Signal(str)
    task_clicked = QtCore.Signal()

    def __init__(
        self, parent: QtWidgets.QWidget, clickable: bool = False
    ) -> None:
        super().__init__(parent)
        icon_color = get_ayon_style().model.palette()[
            "--md-ref-palette-neutral-variant50"
        ]
        icon_label = AYLabel(
            parent=self,
            icon="folder",
            icon_size=16,
            icon_color=icon_color,
        )
        thumbnail_label = QtWidgets.QLabel(self)
        thumbnail_label.setVisible(False)

        # Highlight of clickable parts needs space around the text
        part_margin = 3 if clickable else 0
        layout = AYHBoxLayout(self, margin=0, spacing=4 - part_margin)
        layout.addWidget(icon_label, 0)
        layout.addWidget(thumbnail_label, 0)

        self._clickable = clickable
        self._part_margin = part_margin
        self._icon_label = icon_label
        self._icon_color = icon_color
        self._thumbnail_label = thumbnail_label
        self._thumbnail: QtGui.QPixmap | None = None
        self._layout = layout
        self._labels: list[AYLabel] = []
        self._text = ""
        # Arguments of last 'setText'
        self._title: tuple[str | None, ...] = ("", None, None, None)

    def text(self) -> str:
        return self._text

    def setText(
        self,
        text: str | None,
        task_name: str | None = None,
        task_icon: str | None = None,
        task_icon_color: str | None = None,
    ) -> None:
        """Set context title.

        Args:
            text (str | None): Context title with parts separated by '/'.
            task_name (str | None): Task name, last part of the title with
                this name gets the task type icon.
            task_icon (str | None): Material symbol name of task type.
            task_icon_color (str | None): Color of task type icon.

        """
        title = (text or "", task_name, task_icon, task_icon_color)
        if title == self._title:
            return
        self._title = title
        self._text = text or ""
        self.setToolTip(self._text)
        for label in self._labels:
            self._layout.removeWidget(label)
            label.deleteLater()
        self._labels = []

        self._update_icon()
        parts = [part for part in self._text.split("/") if part]
        for idx, part in enumerate(parts):
            is_last = idx == len(parts) - 1
            is_task = is_last and part == task_name
            if idx:
                self._add_label(AYLabel("/", parent=self, dim=True))
            if is_task and task_icon:
                icon_label = AYLabel(
                    parent=self,
                    icon=task_icon,
                    icon_size=16,
                    icon_color=task_icon_color or self._icon_color,
                )
                icon_label.setContentsMargins(self._part_margin, 0, 0, 0)
                self._add_label(icon_label)

            kwargs = {"parent": self, "dim": not is_last, "bold": is_last}
            if not self._clickable or idx == 0:
                label = AYLabel(part, **kwargs)
            else:
                label = _ClickablePart(part, **kwargs)
                if is_task:
                    label.clicked.connect(self.task_clicked)
                else:
                    label.clicked.connect(functools.partial(
                        self.folder_clicked.emit,
                        "/" + "/".join(parts[1:idx + 1]),
                    ))
            label.setContentsMargins(
                self._part_margin, 0, self._part_margin, 0
            )
            self._add_label(label)

    def set_thumbnail(self, thumbnail: QtGui.QPixmap | None) -> None:
        """Set project thumbnail, it is shown instead of the folder icon.

        Args:
            thumbnail (QtGui.QPixmap | None): Thumbnail, None to show
                the icon.

        """
        self._thumbnail = thumbnail
        if thumbnail is not None:
            self._thumbnail_label.setPixmap(thumbnail)
        self._update_icon()

    def _update_icon(self) -> None:
        has_text = bool(self._text)
        has_thumbnail = self._thumbnail is not None
        self._icon_label.setVisible(has_text and not has_thumbnail)
        self._thumbnail_label.setVisible(has_text and has_thumbnail)

    def _add_label(self, label: AYLabel) -> None:
        self._labels.append(label)
        self._layout.addWidget(label, 0)
