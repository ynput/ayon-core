from __future__ import annotations

from contextlib import contextmanager
from typing import Sequence

from qtpy.QtCore import QEvent, Qt
from qtpy.QtGui import QColor, QFont, QFontMetrics, QPalette
from qtpy.QtWidgets import QStyle

from ..style_types import get_ayon_style

# Dynamic properties Qt sets on a widget when a stylesheet changed its
# minimum / maximum width or height.
_STYLESHEET_SIZE_FLAGS = (
    "_q_stylesheet_minw",
    "_q_stylesheet_minh",
    "_q_stylesheet_maxw",
    "_q_stylesheet_maxh",
)
_QWIDGETSIZE_MAX = 16777215


class StyleMixin:
    """Mixin class for overriding QWidget's font, fontMetrics, and palette
    methods.

    This mixin provides reliable overrides for style-related methods that
    should return the custom style values instead of the default QWidget
    values.

    Fonts:
    - `font()` method returns a QFont instance based on the AYON style.
    - `setFont()` does not set the font but propagates our style's font.
    - NOTE: To actually change a widget's font, use / implement the
    `set_font()` method.
    - `fontMetrics()` method returns a QFontMetrics instance based the current
    style font.

    Palettes:
    - `palette()` method returns a QPalette instance based on the AYON style.
    - `setPalette()` does not set the palette but propagates our style's
    palette.
    - NOTE: To actually change a widget's palette, use / implement the
    `set_palette()` method.

    Sizes:
    - Minimum and maximum sizes a stylesheet sets, e.g. a host application
    stylesheet with `QCheckBox { max-height: 14px; }`, are reverted to the
    widget's own values.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Initialize with our style's default font and palette.
        _style = get_ayon_style()
        # Copy them, changes of the widget must not affect other widgets
        self._style_font: QFont = QFont(_style.model.base_font)
        self._style_palette: QPalette = QPalette(_style.model.base_palette)

    def event(self, event: QEvent) -> bool:
        if event.type() not in (
            QEvent.Type.Polish, QEvent.Type.StyleChange
        ):
            return super().event(event)
        with self._keep_own_size():
            return super().event(event)

    def setStyle(self, style: QStyle) -> None:
        with self._keep_own_size():
            super().setStyle(style)

    def setStyleSheet(self, styleSheet: str) -> None:
        with self._keep_own_size():
            super().setStyleSheet(styleSheet)

    @contextmanager
    def _keep_own_size(self):
        """Revert minimum / maximum sizes a stylesheet sets.

        With an application stylesheet Qt wraps every widget style in a
        stylesheet style, which applies 'min-*' / 'max-*' sizes when the
        widget is polished, reparented or its style changes. Qt flags
        each size it set, an unflagged size is the widget's own.
        """
        own_size = getattr(self, "_own_size", None)
        if own_size is None:
            own_size = [0, 0, _QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX]
            self._own_size = own_size
        min_size = self.minimumSize()
        max_size = self.maximumSize()
        current = (
            min_size.width(),
            min_size.height(),
            max_size.width(),
            max_size.height(),
        )
        for idx, flag in enumerate(_STYLESHEET_SIZE_FLAGS):
            if not self.property(flag):
                own_size[idx] = current[idx]
        yield
        setters = (
            self.setMinimumWidth,
            self.setMinimumHeight,
            self.setMaximumWidth,
            self.setMaximumHeight,
        )
        for flag, setter, value in zip(
            _STYLESHEET_SIZE_FLAGS, setters, own_size
        ):
            if self.property(flag):
                self.setProperty(flag, None)
                setter(value)

    def font(self) -> QFont:
        """Override to return our custom style font and circumvent the
        stylesheets."""
        return QFont(self._style_font)

    def fontMetrics(self) -> QFontMetrics:
        """Override to return our custom style font metrics and circumvent the
        stylesheets."""
        return QFontMetrics(self._style_font)

    def palette(self) -> QPalette:
        """Override to return our custom style palette and circumvent the
        stylesheets."""
        return QPalette(self._style_palette)

    def setFont(self, font: QFont | str | Sequence[str]) -> None:
        """Override to prevent the stylesheet from overriding our style's
        font."""
        if hasattr(super(), "setFont"):
            super().setFont(self._style_font)  # type: ignore

    def setPalette(self, palette: QPalette | Qt.GlobalColor | QColor) -> None:
        """Override to prevent the stylesheet from overriding our style's
        palette."""
        if hasattr(super(), "setPalette"):
            super().setPalette(self._style_palette)  # type: ignore

    def set_font(self, font: QFont) -> None:
        """Set the custom style font.
        This is a default implementation that will be superseded by widgets
        that implement their own `set_font()` method."""
        if hasattr(super(), "set_font"):
            super().set_font(font)  # type: ignore
        else:
            self._style_font = font
        self.setFont(self._style_font)

    def set_palette(self, palette: QPalette) -> None:
        """Set the custom style palette.
        This is a default implementation that will be superseded by widgets
        that implement their own `set_palette()` method."""
        if hasattr(super(), "set_palette"):
            super().set_palette(palette)  # type: ignore
        else:
            self._style_palette = palette
        self.setPalette(self._style_palette)
