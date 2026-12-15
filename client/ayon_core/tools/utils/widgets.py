from __future__ import annotations

import math
from dataclasses import dataclass
from functools import partial
from typing import Optional, List, Set, Any

from qtpy import QtWidgets, QtCore, QtGui
import qargparse
import qtawesome


try:
    import markdown
except Exception:
    markdown = None

from ayon_core.style import (
    get_objected_colors,
    get_style_image_path,
    get_default_tools_icon_color,
)
from ayon_core.lib.attribute_definitions import AbstractAttrDef
from ayon_core.lib import MaterialSymbolsIcon, Logger

from .lib import (
    fit_combobox_popup_to_items,
    get_qt_icon,
    set_style_property,
)

log = Logger.get_logger(__name__)


class FocusSpinBox(QtWidgets.QSpinBox):
    """QSpinBox which allow scroll wheel changes only in active state."""

    def __init__(self, *args, **kwargs):
        super(FocusSpinBox, self).__init__(*args, **kwargs)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()
        else:
            super(FocusSpinBox, self).wheelEvent(event)


class FocusDoubleSpinBox(QtWidgets.QDoubleSpinBox):
    """QDoubleSpinBox which allow scroll wheel changes only in active state."""

    def __init__(self, *args, **kwargs):
        super(FocusDoubleSpinBox, self).__init__(*args, **kwargs)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()
        else:
            super(FocusDoubleSpinBox, self).wheelEvent(event)


class ComboBox(QtWidgets.QComboBox):
    """Base of combobox with pre-implement changes used in tools.

    Combobox is using styled delegate by default so stylesheets are propagated.

    Items are not changed on scroll until the combobox is in focus.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        delegate = QtWidgets.QStyledItemDelegate()
        self.setItemDelegate(delegate)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

        self._delegate = delegate

    def wheelEvent(self, event):
        if self.hasFocus():
            return super().wheelEvent(event)


class CustomTextComboBox(ComboBox):
    """Combobox which can have different text showed."""

    def __init__(self, *args, **kwargs):
        self._custom_text = None
        super().__init__(*args, **kwargs)

    def set_custom_text(self, text=None):
        if self._custom_text != text:
            self._custom_text = text
            self.repaint()

    def showPopup(self):
        fit_combobox_popup_to_items(self)
        super().showPopup()

    def paintEvent(self, event):
        painter = QtWidgets.QStylePainter(self)
        option = QtWidgets.QStyleOptionComboBox()
        self.initStyleOption(option)
        if self._custom_text is not None:
            option.currentText = self._custom_text
        painter.drawComplexControl(QtWidgets.QStyle.CC_ComboBox, option)
        painter.drawControl(QtWidgets.QStyle.CE_ComboBoxLabel, option)


class _Cache:
    _placeholder_color = None

    @classmethod
    def get_placeholder_color(cls):
        if cls._placeholder_color is None:
            color_obj = get_objected_colors("font")
            color = color_obj.get_qcolor()
            color.setAlpha(67)
            cls._placeholder_color = color
        return cls._placeholder_color


class PlaceholderLineEdit(QtWidgets.QLineEdit):
    """Set placeholder color of QLineEdit in Qt 5.12 and higher."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setMaxLength(2147483647)
        # Change placeholder palette color
        if hasattr(QtGui.QPalette, "PlaceholderText"):
            filter_palette = self.palette()
            filter_palette.setColor(
                QtGui.QPalette.PlaceholderText,
                _Cache.get_placeholder_color()
            )
            self.setPalette(filter_palette)


class PlaceholderPlainTextEdit(QtWidgets.QPlainTextEdit):
    """Set placeholder color of QPlainTextEdit in Qt 5.12 and higher."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Change placeholder palette color
        if hasattr(QtGui.QPalette, "PlaceholderText"):
            viewport = self.viewport()
            filter_palette = viewport.palette()
            filter_palette.setColor(
                QtGui.QPalette.PlaceholderText,
                _Cache.get_placeholder_color()
            )
            viewport.setPalette(filter_palette)


class CodePlainTextEdit(PlaceholderPlainTextEdit):
    """Plain text edit for code.

    Uses a monospace font, indents with spaces on Tab, unindents on
    Shift+Tab and can highlight syntax using pygments.

    Args:
        parent (Optional[QtWidgets.QWidget]): Parent widget.
        syntax (Optional[str]): Name or alias of a pygments lexer used
            for syntax highlighting, e.g. 'python'.

    """
    indent = 4

    def __init__(self, parent=None, syntax: Optional[str] = None):
        super().__init__(parent)
        self.setObjectName("CodePlainTextEdit")
        self._highlighter = None
        if syntax:
            self.set_syntax(syntax)

    def set_syntax(self, syntax: Optional[str]) -> bool:
        """Set syntax used for highlighting.

        Args:
            syntax (Optional[str]): Name or alias of a pygments lexer.
                Pass None to disable highlighting.

        Returns:
            bool: Whether highlighting is applied.

        """
        if self._highlighter is not None:
            self._highlighter.setDocument(None)
            self._highlighter.deleteLater()
            self._highlighter = None
            self.setStyleSheet("")

        if not syntax:
            return False

        try:
            from .syntax_highlight import create_syntax_highlighter
        except ImportError:
            log.debug(
                "Syntax highlighting is not available.", exc_info=True
            )
            return False

        try:
            highlighter = create_syntax_highlighter(self.document(), syntax)
        except ValueError:
            log.warning(
                "Failed to apply syntax highlighter.", exc_info=True
            )
            return False

        if highlighter is None:
            log.debug(f"Syntax '{syntax}' is not supported.")
            return False

        # Apply background color from the style
        if background_color := highlighter.style.background_color:
            self.setStyleSheet((
                "QPlainTextEdit {"
                f"background-color: {background_color};"
                "}"
            ))
        self._highlighter = highlighter
        return True

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Backtab:
            self._tab_shift_left()
            event.accept()
            return

        if event.key() == QtCore.Qt.Key_Tab:
            if event.modifiers() == QtCore.Qt.NoModifier:
                self._tab_shift_right()
            event.accept()
            return

        super().keyPressEvent(event)

    def _tab_shift_right(self):
        cursor = self.textCursor()
        selected_text = cursor.selectedText()
        if not selected_text:
            cursor.insertText(" " * self.indent)
            return

        sel_start = cursor.selectionStart()
        sel_end = cursor.selectionEnd()
        cursor.setPosition(sel_end)
        end_line = cursor.blockNumber()
        cursor.setPosition(sel_start)
        while True:
            cursor.movePosition(QtGui.QTextCursor.StartOfLine)
            text = cursor.block().text()
            spaces = len(text) - len(text.lstrip(" "))
            new_spaces = spaces % self.indent
            if not new_spaces:
                new_spaces = self.indent

            cursor.insertText(" " * new_spaces)
            if cursor.blockNumber() == end_line:
                break

            cursor.movePosition(QtGui.QTextCursor.NextBlock)

    def _tab_shift_left(self):
        tmp_cursor = self.textCursor()
        sel_start = tmp_cursor.selectionStart()
        sel_end = tmp_cursor.selectionEnd()

        cursor = QtGui.QTextCursor(self.document())
        cursor.setPosition(sel_end)
        end_line = cursor.blockNumber()
        cursor.setPosition(sel_start)
        while True:
            cursor.movePosition(QtGui.QTextCursor.StartOfLine)
            text = cursor.block().text()
            spaces = len(text) - len(text.lstrip(" "))
            if spaces:
                spaces_to_remove = (spaces % self.indent) or self.indent
                if spaces_to_remove > spaces:
                    spaces_to_remove = spaces

                cursor.setPosition(
                    cursor.position() + spaces_to_remove,
                    QtGui.QTextCursor.KeepAnchor
                )
                cursor.removeSelectedText()

            if cursor.blockNumber() == end_line:
                break

            cursor.movePosition(QtGui.QTextCursor.NextBlock)


class MarkdownLabel(QtWidgets.QLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Enable word wrap by default
        self.setWordWrap(True)

        text_format_available = hasattr(QtCore.Qt, "MarkdownText")
        if text_format_available:
            self.setTextFormat(QtCore.Qt.MarkdownText)

        self._text_format_available = text_format_available

        self.setText(self.text())

    def setText(self, text):
        if not self._text_format_available:
            text = self._md_to_html(text)
        super().setText(text)

    @staticmethod
    def _md_to_html(text):
        if markdown is None:
            # This does add style definition to the markdown which does not
            #   feel natural in the UI (but still better than raw MD).
            doc = QtGui.QTextDocument()
            doc.setMarkdown(text)
            return doc.toHtml()
        return markdown.markdown(text)


class ElideLabel(QtWidgets.QLabel):
    """Label which elide text.

    By default, elide happens on right side. Can be changed with
    'set_elide_mode' method.

    It is not possible to use other features of QLabel like word wrap or
    interactive text. This is a simple label which elide text.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Preferred
        )
        # Store text set during init
        self._text = self.text()
        # Define initial elide mode
        self._elide_mode = QtCore.Qt.ElideRight
        # Make sure that text of QLabel is empty
        super().setText("")

    def setText(self, text):
        # Update private text attribute and force update
        self._text = text
        self.update()

    def setWordWrap(self, word_wrap):
        # Word wrap is not supported in 'ElideLabel'
        if word_wrap:
            raise ValueError("Word wrap is not supported in 'ElideLabel'.")

    def contextMenuEvent(self, event):
        menu = self.create_context_menu(event.pos())
        if menu is None:
            event.ignore()
            return
        event.accept()
        menu.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        menu.popup(event.globalPos())

    def create_context_menu(self, pos):
        if not self._text:
            return None
        menu = QtWidgets.QMenu(self)

        # Copy text action
        copy_action = menu.addAction("Copy")
        copy_action.setObjectName("edit-copy")
        icon = QtGui.QIcon.fromTheme("edit-copy")
        if not icon.isNull():
            copy_action.setIcon(icon)

        copy_action.triggered.connect(self._on_copy_text)
        return menu

    def set_set(self, text):
        self.setText(text)

    def set_elide_mode(self, elide_mode):
        """Change elide type.

        Args:
            elide_mode: Possible elide type. Available in 'QtCore.Qt'
                'ElideLeft', 'ElideRight' and 'ElideMiddle'.

        """
        if elide_mode == QtCore.Qt.ElideNone:
            raise ValueError(
                "Invalid elide type. 'ElideNone' is not supported."
            )

        if elide_mode not in (
            QtCore.Qt.ElideLeft,
            QtCore.Qt.ElideRight,
            QtCore.Qt.ElideMiddle,
        ):
            raise ValueError(f"Unknown value '{elide_mode}'")
        self._elide_mode = elide_mode
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)

        painter = QtGui.QPainter(self)
        fm = painter.fontMetrics()
        elided_line = fm.elidedText(
            self._text, self._elide_mode, self.width()
        )
        painter.drawText(QtCore.QPoint(0, fm.ascent()), elided_line)

    def _on_copy_text(self):
        clipboard = QtWidgets.QApplication.clipboard()
        clipboard.setText(self._text)


class _LocalCache:
    down_arrow_icon = None


def get_down_arrow_icon() -> QtGui.QIcon:
    if _LocalCache.down_arrow_icon is not None:
        return _LocalCache.down_arrow_icon

    normal_pixmap = QtGui.QPixmap(
        get_style_image_path("down_arrow")
    )
    on_pixmap = QtGui.QPixmap(
        get_style_image_path("down_arrow_on")
    )
    disabled_pixmap = QtGui.QPixmap(
        get_style_image_path("down_arrow_disabled")
    )
    icon = QtGui.QIcon(normal_pixmap)
    icon.addPixmap(on_pixmap, QtGui.QIcon.Active)
    icon.addPixmap(disabled_pixmap, QtGui.QIcon.Disabled)
    _LocalCache.down_arrow_icon = icon
    return icon


# These are placeholders for adding style
class HintedLineEditInput(PlaceholderLineEdit):
    pass


class HintedLineEditButton(QtWidgets.QPushButton):
    pass


class HintedLineEdit(QtWidgets.QWidget):
    SEPARATORS: Set[str] = {"---", "---separator---"}
    returnPressed = QtCore.Signal()
    textChanged = QtCore.Signal(str)
    textEdited = QtCore.Signal(str)

    def __init__(
        self,
        options: Optional[List[str]] = None,
        parent: Optional[QtWidgets.QWidget] = None
    ):
        super().__init__(parent)

        text_input = HintedLineEditInput(self)
        options_button = HintedLineEditButton(self)
        options_button.setIcon(get_down_arrow_icon())

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(text_input, 1)
        main_layout.addWidget(options_button, 0)

        # Expand line edit and button vertically so they have same height
        for widget in (text_input, options_button):
            w_size_policy = widget.sizePolicy()
            w_size_policy.setVerticalPolicy(
                QtWidgets.QSizePolicy.MinimumExpanding)
            widget.setSizePolicy(w_size_policy)

        # Set size hint of this frame to fixed so size hint height is
        #   used as fixed height
        size_policy = self.sizePolicy()
        size_policy.setVerticalPolicy(QtWidgets.QSizePolicy.Fixed)
        self.setSizePolicy(size_policy)

        text_input.returnPressed.connect(self.returnPressed)
        text_input.textChanged.connect(self.textChanged)
        text_input.textEdited.connect(self.textEdited)
        options_button.clicked.connect(self._on_options_button_clicked)
        # Stylesheet can't style button by focus of the input
        text_input.installEventFilter(self)

        self._text_input = text_input
        self._options_button = options_button
        self._options = None

        # Set default state
        self.set_options(options)

    def eventFilter(self, obj, event):
        if obj is self._text_input and event.type() in (
            QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut
        ):
            focused = event.type() == QtCore.QEvent.FocusIn
            set_style_property(
                self._options_button, "inputFocus", "1" if focused else ""
            )
        return super().eventFilter(obj, event)

    def text(self) -> str:
        return self._text_input.text()

    def setText(self, text: str):
        self._text_input.setText(text)

    def setPlaceholderText(self, text: str):
        self._text_input.setPlaceholderText(text)

    def placeholderText(self) -> str:
        return self._text_input.placeholderText()

    def setReadOnly(self, state: bool):
        self._text_input.setReadOnly(state)

    def setIcon(self, icon: QtGui.QIcon):
        self._options_button.setIcon(icon)

    def setToolTip(self, text: str):
        self._text_input.setToolTip(text)

    def set_button_tool_tip(self, text: str):
        self._options_button.setToolTip(text)

    def set_options(self, options: Optional[List[str]] = None):
        self._options = options
        self._options_button.setEnabled(bool(options))

    def sizeHint(self) -> QtCore.QSize:
        hint = super().sizeHint()
        tsz = self._text_input.sizeHint()
        bsz = self._options_button.sizeHint()
        hint.setHeight(max(tsz.height(), bsz.height()))
        return hint

    # Adds ability to change style of the widgets
    # - because style change of the 'HintedLineEdit' may not propagate
    #   correctly 'HintedLineEditInput' and 'HintedLineEditButton'
    def set_text_widget_object_name(self, name: str):
        self._text_input.setObjectName(name)

    def set_text_widget_property(self, name: str, value: Any):
        set_style_property(self._text_input, name, value)

    def set_button_widget_object_name(self, name: str):
        self._text_input.setObjectName(name)

    def set_button_widget_property(self, name: str, value: Any):
        set_style_property(self._options_button, name, value)

    def _on_options_button_clicked(self):
        if not self._options:
            return

        menu = QtWidgets.QMenu(self)
        menu.triggered.connect(self._on_option_action)
        for option in self._options:
            if option in self.SEPARATORS:
                menu.addSeparator()
            else:
                menu.addAction(option)

        rect = self._options_button.rect()
        pos = self._options_button.mapToGlobal(rect.bottomLeft())
        menu.exec_(pos)

    def _on_option_action(self, action):
        self.setText(action.text())


class ExpandingTextEdit(QtWidgets.QTextEdit):
    """QTextEdit which does not have sroll area but expands height."""

    def __init__(self, parent=None):
        super().__init__(parent)

        size_policy = self.sizePolicy()
        size_policy.setHeightForWidth(True)
        size_policy.setVerticalPolicy(QtWidgets.QSizePolicy.Preferred)
        self.setSizePolicy(size_policy)

        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)

        doc = self.document()
        doc.contentsChanged.connect(self._on_doc_change)

    def _on_doc_change(self):
        self.updateGeometry()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        margins = self.contentsMargins()

        document_width = 0
        margins_size = margins.left() + margins.right()
        if width >= margins_size:
            document_width = width - margins_size

        document = self.document().clone()
        document.setTextWidth(document_width)

        return math.ceil(
            margins.top()
            + document.size().height()
            + margins.bottom()
            + 2
        )

    def sizeHint(self):
        width = super().sizeHint().width()
        return QtCore.QSize(width, self.heightForWidth(width))


class BaseClickableFrame(QtWidgets.QFrame):
    """Widget that catch left mouse click and can trigger a callback.

    Callback is defined by overriding `_mouse_release_callback`.
    """
    def __init__(self, parent):
        super().__init__(parent)

        self._mouse_pressed = False

    def _mouse_release_callback(self):
        pass

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.isAccepted():
            return
        if event.button() == QtCore.Qt.LeftButton:
            self._mouse_pressed = True
            event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._mouse_pressed = self._mouse_pressed, False
        super().mouseReleaseEvent(event)
        if event.isAccepted():
            return

        accepted = pressed and self.rect().contains(event.pos())
        if accepted:
            event.accept()
            self._mouse_release_callback()


class ClickableFrame(BaseClickableFrame):
    """Extended clickable frame which triggers 'clicked' signal."""
    clicked = QtCore.Signal()

    def _mouse_release_callback(self):
        self.clicked.emit()


class ClickableLabel(QtWidgets.QLabel):
    """Label that catch left mouse click and can trigger 'clicked' signal."""
    clicked = QtCore.Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._mouse_pressed = False

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._mouse_pressed = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._mouse_pressed:
            self._mouse_pressed = False
            if self.rect().contains(event.pos()):
                self.clicked.emit()

        super().mouseReleaseEvent(event)


class ExpandBtnLabel(QtWidgets.QLabel):
    """Label showing expand icon meant for ExpandBtn."""
    state_changed = QtCore.Signal()

    branch_closed_path = get_style_image_path("branch_closed")
    branch_open_path = get_style_image_path("branch_open")

    def __init__(self, parent):
        super(ExpandBtnLabel, self).__init__(parent)
        self._source_collapsed_pix = self._create_collapsed_pixmap()
        self._source_expanded_pix = self._create_expanded_pixmap()

        self._current_image = self._source_collapsed_pix
        self._collapsed = True

    def _create_collapsed_pixmap(self):
        return QtGui.QPixmap(self.branch_closed_path)

    def _create_expanded_pixmap(self):
        return QtGui.QPixmap(self.branch_open_path)

    @property
    def collapsed(self):
        return self._collapsed

    def set_collapsed(self, collapsed=None):
        if collapsed is None:
            collapsed = not self._collapsed
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        if collapsed:
            self._current_image = self._source_collapsed_pix
        else:
            self._current_image = self._source_expanded_pix
        self._set_resized_pix()
        self.state_changed.emit()

    def resizeEvent(self, event):
        self._set_resized_pix()
        super(ExpandBtnLabel, self).resizeEvent(event)

    def _set_resized_pix(self):
        size = int(self.fontMetrics().height() / 2)
        if size < 1:
            size = 1
        size += size % 2
        self.setPixmap(
            self._current_image.scaled(
                size,
                size,
                QtCore.Qt.KeepAspectRatio,
                QtCore.Qt.SmoothTransformation
            )
        )


class ExpandBtn(ClickableFrame):
    state_changed = QtCore.Signal()

    def __init__(self, parent=None):
        super(ExpandBtn, self).__init__(parent)

        pixmap_label = self._create_pix_widget(self)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(pixmap_label)

        pixmap_label.state_changed.connect(self.state_changed)

        self._pixmap_label = pixmap_label

    def _create_pix_widget(self, parent=None):
        if parent is None:
            parent = self
        return ExpandBtnLabel(parent)

    @property
    def collapsed(self):
        return self._pixmap_label.collapsed

    def set_collapsed(self, collapsed=None):
        self._pixmap_label.set_collapsed(collapsed)


class ClassicExpandBtnLabel(ExpandBtnLabel):
    right_arrow_path = get_style_image_path("right_arrow")
    down_arrow_path = get_style_image_path("down_arrow")

    def _normalize_pixmap(self, pixmap):
        if pixmap.width() == pixmap.height():
            return pixmap
        width = pixmap.width()
        height = pixmap.height()
        size = max(width, height)
        pos_x = 0
        pos_y = 0
        if width > height:
            pos_y = (size - height) // 2
        else:
            pos_x = (size - width) // 2

        new_pix = QtGui.QPixmap(size, size)
        new_pix.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(new_pix)
        render_hints = (
            QtGui.QPainter.Antialiasing
            | QtGui.QPainter.SmoothPixmapTransform
        )
        painter.setRenderHints(render_hints)
        painter.drawPixmap(QtCore.QPoint(pos_x, pos_y), pixmap)
        painter.end()
        return new_pix

    def _create_collapsed_pixmap(self):
        return self._normalize_pixmap(QtGui.QPixmap(self.right_arrow_path))

    def _create_expanded_pixmap(self):
        return self._normalize_pixmap(QtGui.QPixmap(self.down_arrow_path))


class ClassicExpandBtn(ExpandBtn):
    """Same as 'ExpandBtn' but with arrow images."""

    def _create_pix_widget(self, parent=None):
        if parent is None:
            parent = self
        return ClassicExpandBtnLabel(parent)


class ImageButton(QtWidgets.QPushButton):
    """PushButton with icon and size of font.

    Using font metrics height as icon size reference.

    TODO:
    - handle changes of screen (different resolution)
    """

    def __init__(self, *args, **kwargs):
        super(ImageButton, self).__init__(*args, **kwargs)
        self.setObjectName("ImageButton")

    def _change_size(self):
        font_height = self.fontMetrics().height()
        self.setIconSize(QtCore.QSize(font_height, font_height))

    def showEvent(self, event):
        super(ImageButton, self).showEvent(event)

        self._change_size()

    def sizeHint(self):
        return self.iconSize()


class IconButton(QtWidgets.QPushButton):
    """PushButton with icon and size of font.

    Using font metrics height as icon size reference.
    """

    def __init__(self, *args, **kwargs):
        super(IconButton, self).__init__(*args, **kwargs)
        self.setObjectName("IconButton")

    def sizeHint(self):
        result = super(IconButton, self).sizeHint()
        icon_h = self.iconSize().height()
        font_height = self.fontMetrics().height()
        text_set = bool(self.text())
        if not text_set and icon_h < font_height:
            new_size = result.height() - icon_h + font_height
            result.setHeight(new_size)
            result.setWidth(new_size)

        return result


class PixmapLabel(QtWidgets.QLabel):
    """Label resizing image to height of font."""
    def __init__(self, pixmap, parent):
        super(PixmapLabel, self).__init__(parent)
        self._empty_pixmap = QtGui.QPixmap(0, 0)
        self._source_pixmap = pixmap

        self._last_width = 0
        self._last_height = 0

    def set_source_pixmap(self, pixmap):
        """Change source image."""
        self._source_pixmap = pixmap
        self._set_resized_pix()

    def _get_pix_size(self):
        size = self.fontMetrics().height()
        size += size % 2
        return size, size

    def minimumSizeHint(self):
        width, height = self._get_pix_size()
        if width != self._last_width or height != self._last_height:
            self._set_resized_pix()
        return QtCore.QSize(width, height)

    def _set_resized_pix(self):
        if self._source_pixmap is None:
            self.setPixmap(self._empty_pixmap)
            return
        width, height = self._get_pix_size()
        self.setPixmap(
            self._source_pixmap.scaled(
                width,
                height,
                QtCore.Qt.KeepAspectRatio,
                QtCore.Qt.SmoothTransformation
            )
        )
        self._last_width = width
        self._last_height = height

    def resizeEvent(self, event):
        self._set_resized_pix()
        super().resizeEvent(event)


class PixmapButtonPainter(QtWidgets.QWidget):
    def __init__(self, pixmap, parent):
        super(PixmapButtonPainter, self).__init__(parent)

        self._pixmap = pixmap
        self._cached_pixmap = None
        self._disabled = False

    def resizeEvent(self, event):
        super(PixmapButtonPainter, self).resizeEvent(event)
        self._cached_pixmap = None
        self.repaint()

    def set_enabled(self, enabled):
        if self._disabled != enabled:
            return
        self._disabled = not enabled
        self.repaint()

    def set_pixmap(self, pixmap):
        self._pixmap = pixmap
        self._cached_pixmap = None

        self.repaint()

    def _cache_pixmap(self):
        size = self.size()
        self._cached_pixmap = self._pixmap.scaled(
            size.width(),
            size.height(),
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation
        )

    def paintEvent(self, event):
        painter = QtGui.QPainter()
        painter.begin(self)
        if self._pixmap is None:
            painter.end()
            return

        render_hints = (
            QtGui.QPainter.Antialiasing
            | QtGui.QPainter.SmoothPixmapTransform
        )

        painter.setRenderHints(render_hints)
        if self._cached_pixmap is None:
            self._cache_pixmap()

        if self._disabled:
            painter.setOpacity(0.5)
        painter.drawPixmap(0, 0, self._cached_pixmap)

        painter.end()


class PixmapButton(ClickableFrame):
    def __init__(self, pixmap=None, parent=None):
        super(PixmapButton, self).__init__(parent)

        button_painter = PixmapButtonPainter(pixmap, self)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(2, 2, 2, 2)

        self._button_painter = button_painter

    def setContentsMargins(self, *args):
        layout = self.layout()
        layout.setContentsMargins(*args)
        self._update_painter_geo()

    def setEnabled(self, enabled):
        self._button_painter.set_enabled(enabled)
        super(PixmapButton, self).setEnabled(enabled)

    def set_pixmap(self, pixmap):
        self._button_painter.set_pixmap(pixmap)

    def sizeHint(self):
        font_height = self.fontMetrics().height()
        return QtCore.QSize(font_height, font_height)

    def resizeEvent(self, event):
        super(PixmapButton, self).resizeEvent(event)
        self._update_painter_geo()

    def showEvent(self, event):
        super(PixmapButton, self).showEvent(event)
        self._update_painter_geo()

    def _update_painter_geo(self):
        size = self.size()
        layout = self.layout()
        left, top, right, bottom = layout.getContentsMargins()
        self._button_painter.setGeometry(
            left,
            top,
            size.width() - (left + right),
            size.height() - (top + bottom)
        )


class OptionalMenu(QtWidgets.QMenu):
    """A subclass of `QtWidgets.QMenu` to work with `OptionalAction`

    This menu has reimplemented `mouseReleaseEvent`, `mouseMoveEvent` and
    `leaveEvent` to provide better action highlighting and triggering for
    actions that were instances of `QtWidgets.QWidgetAction`.

    """
    def mouseReleaseEvent(self, event):
        """Emit option clicked signal if mouse released on it"""
        active = self.actionAt(event.pos())
        if isinstance(active, OptionalAction) and active.use_option:
            option = active.get_option_at(event.globalPos())
            if option is not None:
                option.clicked.emit()
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        """Add highlight to active action"""
        active = self.actionAt(event.pos())
        for action in self.actions():
            if isinstance(action, OptionalAction):
                action.set_highlight(action is active, event.globalPos())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        """Remove highlight from all actions"""
        for action in self.actions():
            if isinstance(action, OptionalAction):
                action.set_highlight(False)
        super().leaveEvent(event)


@dataclass
class OptionBoxItem:
    """Definition of option box shown next to `OptionalAction`.

    Args:
        identifier (Optional[str]): Identifier stored to
            'OptionalAction.option_identifier' when the box is clicked.
        icon (Optional[QtGui.QIcon]): Icon of the box. Default option box
            icon is used if not set.
        tooltip (Optional[str]): Tooltip of the box. Option tip of
            the action is used if not set.

    """
    identifier: Optional[str] = None
    icon: Optional[QtGui.QIcon] = None
    tooltip: Optional[str] = None


class OptionalAction(QtWidgets.QWidgetAction):
    """Menu action with option boxes

    A menu action like Maya's menu item with option box, implemented by
    subclassing `QtWidgets.QWidgetAction`. Multiple option boxes can be
    defined using 'option_boxes', one default option box is shown
    if 'use_option' is 'True' and 'option_boxes' are not passed.

    """

    def __init__(self, label, icon, use_option, parent, option_boxes=None):
        super().__init__(parent)
        if option_boxes is None:
            option_boxes = [OptionBoxItem()] if use_option else []
        self.label = label
        self.icon = icon
        self.option_boxes: List[OptionBoxItem] = list(option_boxes)
        self.use_option = bool(self.option_boxes)
        self.option_tip = ""
        self.option_identifier = None
        self.widget = None

    def createWidget(self, parent):
        widget = OptionalActionWidget(self.label, parent)
        self.widget = widget

        if self.icon:
            widget.setIcon(self.icon)

        for box_item in self.option_boxes:
            option = widget.add_option(box_item.icon)
            option.setToolTip(box_item.tooltip or self.option_tip)
            option.clicked.connect(
                partial(self.on_option, box_item.identifier)
            )

        return widget

    def set_option_tip(self, options):
        sep = "\n\n"
        if not options or not isinstance(options[0], AbstractAttrDef):
            def mak(opt):
                return opt["name"] + " :\n    " + opt["help"]
            self.option_tip = sep.join(mak(opt) for opt in options)
            return

        option_items = []
        for option in options:
            option_lines = []
            if option.label:
                option_lines.append(
                    "{} ({}) :".format(option.label, option.key)
                )
            else:
                option_lines.append("{} :".format(option.key))

            if option.tooltip:
                option_lines.append("    - {}".format(option.tooltip))
            option_items.append("\n".join(option_lines))

        self.option_tip = sep.join(option_items)

    def on_option(self, identifier=None):
        self.option_identifier = identifier

    def get_option_at(self, global_pos):
        """Option box under global position.

        Returns:
            Optional[OptionBox]: Option box widget or 'None'.

        """
        if self.widget is None:
            return None
        return self.widget.get_option_at(global_pos)

    def set_highlight(self, state, global_pos=None):
        if self.widget is None:
            return
        self.widget.set_hover_properties(
            state, self.get_option_at(global_pos)
        )


class OptionalActionWidget(QtWidgets.QWidget):
    """Main widget class for `OptionalAction`"""

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.setObjectName("OptionalAction")
        # Allow stylesheet to paint hover background of the whole row
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)

        body_widget = QtWidgets.QWidget(self)
        body_widget.setObjectName("OptionalActionBody")

        icon = QtWidgets.QLabel(body_widget)
        label = QtWidgets.QLabel(label, body_widget)
        # (NOTE) For removing ugly QLable shadow FX when highlighted in Nuke.
        #   See https://stackoverflow.com/q/52838690/4145300
        label.setStyle(QtWidgets.QStyleFactory.create("Plastique"))

        label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.NoTextInteraction,
        )
        label.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True
        )

        icon.setFixedSize(24, 16)

        body_layout = QtWidgets.QHBoxLayout(body_widget)
        body_layout.setContentsMargins(4, 0, 4, 0)
        body_layout.setSpacing(2)
        body_layout.addWidget(icon)
        body_layout.addWidget(label)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(2, 1, 6, 1)
        layout.setSpacing(2)
        layout.addWidget(body_widget, 1)

        body_widget.setMouseTracking(True)
        label.setMouseTracking(True)
        self.setMouseTracking(True)
        self.setFixedHeight(32)

        self.icon = icon
        self.label = label
        self.options: List[OptionBox] = []
        self.body = body_widget
        self._layout = layout

    def add_option(self, icon=None):
        """Add option box to the right side of the action.

        Args:
            icon (Optional[QtGui.QIcon]): Icon of the option box.

        Returns:
            OptionBox: Created option box.

        """
        option = OptionBox(self, icon)
        option.setObjectName("OptionalActionOption")
        option.setFixedSize(24, 24)
        option.setMouseTracking(True)
        self._layout.addWidget(option)
        self.options.append(option)
        return option

    def get_option_at(self, global_pos):
        for option in self.options:
            if option.is_hovered(global_pos):
                return option
        return None

    def set_hover_properties(self, hovered, hovered_option=None):
        row_state = ""
        if hovered:
            row_state = "hover"

        if self.property("state") != row_state:
            self.setProperty("state", row_state)
            self.style().polish(self)

        for option in self.options:
            option_state = "hover" if option is hovered_option else ""
            if option.property("state") != option_state:
                option.setProperty("state", option_state)
                option.style().polish(option)

    def setIcon(self, icon):
        pixmap = icon.pixmap(16, 16)
        self.icon.setPixmap(pixmap)


class OptionBox(QtWidgets.QLabel):
    """Option box widget class for `OptionalActionWidget`"""

    clicked = QtCore.Signal()

    def __init__(self, parent, icon=None):
        super(OptionBox, self).__init__(parent)

        self.setAlignment(QtCore.Qt.AlignCenter)

        if icon is None:
            icon = qtawesome.icon("fa.sticky-note-o", color="#c6c6c6")
        pixmap = icon.pixmap(16, 16)
        self.setPixmap(pixmap)

    def is_hovered(self, global_pos):
        if global_pos is None:
            return False
        pos = self.mapFromGlobal(global_pos)
        if isinstance(pos, QtCore.QPointF):
            pos = pos.toPoint()
        return self.rect().contains(pos)


class OptionDialog(QtWidgets.QDialog):
    """Option dialog shown by option box"""

    def __init__(self, parent=None):
        super(OptionDialog, self).__init__(parent)
        self.setModal(True)
        self._options = dict()

    def create(self, options):
        parser = qargparse.QArgumentParser(arguments=options)

        decision_widget = QtWidgets.QWidget(self)
        accept_btn = QtWidgets.QPushButton("Accept", decision_widget)
        cancel_btn = QtWidgets.QPushButton("Cancel", decision_widget)

        decision_layout = QtWidgets.QHBoxLayout(decision_widget)
        decision_layout.setContentsMargins(9, 9, 9, 9)
        decision_layout.setSpacing(6)
        decision_layout.addWidget(accept_btn)
        decision_layout.addWidget(cancel_btn)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(11, 11, 11, 11)
        layout.setSpacing(6)
        layout.addWidget(parser)
        layout.addWidget(decision_widget)

        accept_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        parser.changed.connect(self.on_changed)

    def on_changed(self, argument):
        self._options[argument["name"]] = argument.read()

    def parse(self):
        return self._options.copy()


class SeparatorWidget(QtWidgets.QFrame):
    """Prepared widget that can be used as separator with predefined color.

    Args:
        size (int): Size of separator (width or height).
        orientation (Qt.Horizontal|Qt.Vertical): Orintation of widget.
        parent (QtWidgets.QWidget): Parent widget.
    """

    def __init__(self, size=2, orientation=QtCore.Qt.Horizontal, parent=None):
        super(SeparatorWidget, self).__init__(parent)

        self.setObjectName("Separator")

        maximum_width = self.maximumWidth()
        maximum_height = self.maximumHeight()

        self._size = None
        self._orientation = orientation
        self._maximum_width = maximum_width
        self._maximum_height = maximum_height
        self.set_size(size)

    def set_size(self, size):
        if size != self._size:
            self._set_size(size)

    def _set_size(self, size):
        if self._orientation == QtCore.Qt.Vertical:
            self.setMinimumWidth(size)
            self.setMaximumWidth(size)
        else:
            self.setMinimumHeight(size)
            self.setMaximumHeight(size)

        self._size = size

    def set_orientation(self, orientation):
        if self._orientation == orientation:
            return

        # Reset min/max sizes in opposite direction
        if self._orientation == QtCore.Qt.Vertical:
            self.setMinimumHeight(0)
            self.setMaximumHeight(self._maximum_height)
        else:
            self.setMinimumWidth(0)
            self.setMaximumWidth(self._maximum_width)

        self._orientation = orientation

        self._set_size(self._size)


class PressHoverButton(QtWidgets.QPushButton):
    _mouse_pressed = False
    _mouse_hovered = False
    change_state = QtCore.Signal(bool)

    @property
    def mouse_pressed(self):
        return self._mouse_pressed

    @property
    def mouse_hovered(self):
        return self._mouse_hovered

    def mousePressEvent(self, event):
        self._mouse_pressed = True
        self._mouse_hovered = True
        self.change_state.emit(self._mouse_hovered)
        super(PressHoverButton, self).mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._mouse_pressed = False
        self._mouse_hovered = False
        self.change_state.emit(self._mouse_hovered)
        super(PressHoverButton, self).mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        mouse_pos = self.mapFromGlobal(QtGui.QCursor.pos())
        under_mouse = self.rect().contains(mouse_pos)
        if under_mouse != self._mouse_hovered:
            self._mouse_hovered = under_mouse
            self.change_state.emit(self._mouse_hovered)

        super(PressHoverButton, self).mouseMoveEvent(event)


def get_refresh_icon():
    return get_qt_icon(
        MaterialSymbolsIcon(
            name="sync",
            color=get_default_tools_icon_color(),
        )
    )


def get_go_to_current_icon():
    return get_qt_icon(
        MaterialSymbolsIcon(
            name="my_location",
            color=get_default_tools_icon_color(),
        )
    )


class VerticalExpandButton(QtWidgets.QPushButton):
    """Button which is expanding vertically.

    By default, button is a little bit smaller than other widgets like
        QLineEdit. This button is expanding vertically to match size of
        other widgets, next to it.
    """

    def __init__(self, parent=None):
        super(VerticalExpandButton, self).__init__(parent)

        sp = self.sizePolicy()
        sp.setVerticalPolicy(QtWidgets.QSizePolicy.Minimum)
        self.setSizePolicy(sp)


class SquareButton(QtWidgets.QPushButton):
    """Make button square shape.

    Change width to match height on resize.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        sp = self.sizePolicy()
        sp.setVerticalPolicy(QtWidgets.QSizePolicy.Minimum)
        sp.setHorizontalPolicy(QtWidgets.QSizePolicy.Minimum)
        self.setSizePolicy(sp)
        self._ideal_width = None

    def showEvent(self, event):
        super().showEvent(event)
        self._ideal_width = self.height()
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._ideal_width = self.height()
        self.updateGeometry()

    def sizeHint(self):
        sh = super().sizeHint()
        ideal_width = self._ideal_width
        if ideal_width is None:
            ideal_width = sh.height()
        sh.setWidth(ideal_width)
        return sh


class RefreshButton(VerticalExpandButton):
    def __init__(self, parent=None):
        super(RefreshButton, self).__init__(parent)
        self.setToolTip("Refresh")
        self.setIcon(get_refresh_icon())


class GoToCurrentButton(VerticalExpandButton):
    def __init__(self, parent=None):
        super(GoToCurrentButton, self).__init__(parent)
        self.setToolTip("Select the current context")
        self.setIcon(get_go_to_current_icon())
