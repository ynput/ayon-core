from __future__ import annotations

import typing

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.ui.components import AYButton, AYHBoxLayout

if typing.TYPE_CHECKING:
    from .typing import TabIdentifier


_BADGE_GAP = 6


class PublisherTabBtn(AYButton):
    tab_clicked = QtCore.Signal(str)

    def __init__(
        self,
        identifier: TabIdentifier,
        label: str,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(
            label,
            parent,
            variant=AYButton.Variants.Nav,
            checkable=True,
        )
        self._identifier: TabIdentifier = identifier
        self._active: bool = False
        self._badge_text: str = ""
        self._badge_color: QtGui.QColor | None = None
        self._badge_text_color: QtGui.QColor | None = None

        self.clicked.connect(self._on_click)

    def set_badge(
        self,
        text: str,
        color: str | None = None,
        text_color: str | None = None,
    ) -> None:
        """Show small count badge after the label."""
        self._badge_text = text
        self._badge_color = QtGui.QColor(color) if color else None
        self._badge_text_color = (
            QtGui.QColor(text_color) if text_color else None
        )
        # Label is drawn on the left to leave room for the badge
        self._label_alignment = QtCore.Qt.AlignLeft if text else None
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QtCore.QSize:
        size = super().sizeHint()
        if self._badge_text:
            size.setWidth(
                size.width() + self._get_badge_rect().width() + _BADGE_GAP
            )
        return size

    def _get_badge_font(self) -> QtGui.QFont:
        font = QtGui.QFont(self.font())
        font.setPointSizeF(max(font.pointSizeF() - 2, 6))
        font.setBold(True)
        return font

    def _get_badge_rect(self) -> QtCore.QRect:
        metrics = QtGui.QFontMetrics(self._get_badge_font())
        height = metrics.height() + 2
        width = max(height, metrics.horizontalAdvance(self._badge_text) + 8)
        return QtCore.QRect(0, 0, width, height)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        super().paintEvent(event)
        if not self._badge_text or self._badge_color is None:
            return

        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        content_rect = self.style().subElementRect(
            QtWidgets.QStyle.SE_PushButtonContents, option, self
        )
        label_width = self.fontMetrics().horizontalAdvance(self.text())
        rect = self._get_badge_rect()
        left = content_rect.left() + label_width + _BADGE_GAP
        rect.moveTopLeft(
            QtCore.QPoint(left, (self.height() - rect.height()) // 2)
        )

        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(self._badge_color)
        radius = rect.height() / 2
        painter.drawRoundedRect(rect, radius, radius)
        painter.setFont(self._get_badge_font())
        painter.setPen(self._badge_text_color or QtGui.QColor("black"))
        painter.drawText(rect, QtCore.Qt.AlignCenter, self._badge_text)

    def _on_click(self) -> None:
        # Only 'set_current_tab' changes the checked state
        self.setChecked(self._active)
        self.tab_clicked.emit(self.identifier)

    @property
    def identifier(self) -> TabIdentifier:
        return self._identifier

    def activate(self) -> None:
        if self._active:
            return
        self._active = True
        self.setChecked(True)

    def deactivate(self) -> None:
        if not self._active:
            return
        self._active = False
        self.setChecked(False)


class PublisherTabsWidget(QtWidgets.QWidget):
    tab_changed = QtCore.Signal(str, str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)

        btns_layout = AYHBoxLayout(self, margin=0, spacing=4)

        self._btns_layout = btns_layout

        self._current_identifier: TabIdentifier | None = None
        self._buttons_by_identifier: dict[str, PublisherTabBtn] = {}

    def is_current_tab(self, identifier: TabIdentifier) -> bool:
        return self._current_identifier == identifier

    def add_tab(
        self, label: str, identifier: TabIdentifier
    ) -> PublisherTabBtn:
        button = PublisherTabBtn(identifier, label, self)
        button.tab_clicked.connect(self._on_tab_click)
        self._btns_layout.addWidget(button, 0)
        self._buttons_by_identifier[identifier] = button

        if self._current_identifier is None:
            self.set_current_tab(identifier)
        return button

    def set_current_tab(self, identifier: TabIdentifier) -> None:
        if identifier == self._current_identifier:
            return

        new_btn = self._buttons_by_identifier.get(identifier)
        if new_btn is None:
            return

        old_identifier = self._current_identifier
        old_btn = self._buttons_by_identifier.get(old_identifier)
        self._current_identifier = identifier

        if old_btn is not None:
            old_btn.deactivate()
        new_btn.activate()
        self.tab_changed.emit(old_identifier, identifier)

    def current_tab(self) -> TabIdentifier | None:
        return self._current_identifier

    def set_tab_badge(
        self,
        identifier: TabIdentifier,
        text: str,
        color: str | None = None,
        text_color: str | None = None,
    ) -> None:
        button = self._buttons_by_identifier.get(identifier)
        if button is not None:
            button.set_badge(text, color, text_color)

    def _on_tab_click(self, identifier: TabIdentifier) -> None:
        self.set_current_tab(identifier)
