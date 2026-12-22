from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import logging
from math import ceil
import time
import typing

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.tools.utils import (
    ElideLabel,
    SeparatorWidget,
    MultiSelectionComboBox,
    get_qt_icon,
)
from ayon_core.pipeline.publish.report import PublishReport
from ayon_core.ui.components import (
    AYButton,
    AYCheckBox,
    AYFrame,
    AYLineEdit,
    AYSpinBox,
    AYTabBar,
)
from ayon_core.ui.style_types import get_ayon_style

from .constants import (
    ITEM_ID_ROLE,
    ITEM_IS_GROUP_ROLE,
    ITEM_KEY_ROLE,
)
from .delegates import GroupItemDelegate
from .model import (
    InstancesModel,
    InstanceProxyModel,
    PluginsModel,
    PluginProxyModel
)

if typing.TYPE_CHECKING:
    from ayon_core.pipeline.publish.report import (
        ReportLog,
        PublishPluginReportInfo,
    )

FILEPATH_ROLE = QtCore.Qt.UserRole + 1
TRACEBACK_ROLE = QtCore.Qt.UserRole + 2
IS_DETAIL_ITEM_ROLE = QtCore.Qt.UserRole + 3


def get_pretty_milliseconds(value: int) -> str:
    if value < 1000:
        return f"{value:.3f}ms"
    value /= 1000
    if value < 60:
        return f"{value:.2f}s"
    seconds = int(value % 60)
    value /= 60
    if value < 60:
        return f"{value:.2f}m {seconds:.2f}s"
    minutes = int(value % 60)
    value /= 60
    return f"{value:.2f}h {minutes:.2f}m"


class PluginLoadReportModel(QtGui.QStandardItemModel):
    _blocking_icon = None

    def __init__(self):
        super().__init__()
        self._traceback_by_filepath = {}
        self._items_by_filepath = {}
        self._blocking_crashed_paths = set()
        self._is_active = True
        self._need_refresh = False

    def set_active(self, is_active):
        if self._is_active is is_active:
            return
        self._is_active = is_active
        self._update_items()

    def set_report(self, report: PublishReport | None) -> None:
        self._need_refresh = True
        if report is None:
            self._traceback_by_filepath.clear()
            self._update_items()
            return

        filepaths = set(report.crashed_filepaths.keys())
        to_remove = set(self._traceback_by_filepath) - filepaths
        for filepath in filepaths:
            self._traceback_by_filepath[filepath] = (
                report.crashed_filepaths[filepath]
            )

        for filepath in to_remove:
            self._traceback_by_filepath.pop(filepath)
        self._blocking_crashed_paths = set(report.blocking_crashed_paths)
        self._update_items()

    def _update_items(self):
        if not self._is_active or not self._need_refresh:
            return
        parent = self.invisibleRootItem()
        if not self._traceback_by_filepath:
            parent.removeRows(0, parent.rowCount())
            self._items_by_filepath = {}
            return

        new_items = []
        new_items_by_filepath = {}
        to_remove = (
            set(self._items_by_filepath) - set(self._traceback_by_filepath)
        )
        for filepath in self._traceback_by_filepath:
            item = self._items_by_filepath.get(filepath)
            if item is None:
                item = QtGui.QStandardItem(filepath)
                new_items.append(item)
                new_items_by_filepath[filepath] = item
                self._items_by_filepath[filepath] = item

            icon = None
            if filepath.replace("\\", "/") in self._blocking_crashed_paths:
                icon = self._get_blocking_icon()

            item.setData(icon, QtCore.Qt.DecorationRole)

        if new_items:
            parent.appendRows(new_items)

        for filepath, item in new_items_by_filepath.items():
            traceback_txt = self._traceback_by_filepath[filepath]
            detail_item = QtGui.QStandardItem()
            detail_item.setData(filepath, FILEPATH_ROLE)
            detail_item.setData(traceback_txt, TRACEBACK_ROLE)
            detail_item.setData(True, IS_DETAIL_ITEM_ROLE)
            item.appendRow(detail_item)

        for filepath in to_remove:
            item = self._items_by_filepath.pop(filepath)
            parent.removeRow(item.row())

    @classmethod
    def _get_blocking_icon(cls):
        if cls._blocking_icon is None:
            cls._blocking_icon = get_qt_icon(
                MaterialSymbolsIcon("block", color="red")
            )
        return cls._blocking_icon


class PluginLoadDetailWidget(QtWidgets.QTextEdit):
    def __init__(self, filepath: str, traceback_txt: str, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.setReadOnly(True)
        # 'insertText' is literal: no html parsing, nothing to escape
        bold = QtGui.QTextCharFormat()
        bold.setFontWeight(QtGui.QFont.Bold)
        regular = QtGui.QTextCharFormat()
        mono = QtGui.QTextCharFormat()
        mono.setFontFixedPitch(True)
        mono.setFontFamilies(["Noto Sans Mono"])
        cursor = QtGui.QTextCursor(self.document())
        cursor.insertText("Filepath:\n", bold)
        cursor.insertText(f"{filepath}\n\n", regular)
        cursor.insertText("Traceback:\n", bold)
        cursor.insertText(traceback_txt.rstrip("\n"), mono)
        self.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)
        self.setWordWrapMode(
            QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere
        )

    def sizeHint(self):
        content_margins = (
            self.contentsMargins().top()
            + self.contentsMargins().bottom()
        )
        size = self.document().documentLayout().documentSize().toSize()
        size.setHeight(size.height() + content_margins)
        return size


class _DetailItemDelegate(QtWidgets.QStyledItemDelegate):
    """Detail widget starts under the file path, not one level deeper."""

    def updateEditorGeometry(self, editor, option, index):
        rect = QtCore.QRect(option.rect)
        rect.setLeft(rect.left() - self.parent().indentation())
        editor.setGeometry(rect)


class _CrashedPluginsView(QtWidgets.QTreeView):
    """Rows covered by a detail widget are not highlighted around it."""

    def drawRow(self, painter, option, index):
        if not index.data(IS_DETAIL_ITEM_ROLE):
            super().drawRow(painter, option, index)


class PluginLoadReportWidget(QtWidgets.QWidget):
    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)

        frame = AYFrame(self, variant=AYFrame.Variants.Low)
        view = _CrashedPluginsView(frame)
        view.setObjectName("CrashedPluginsView")
        view.setIndentation(20)
        view.setItemDelegate(_DetailItemDelegate(view))
        view.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        view.setTextElideMode(QtCore.Qt.ElideLeft)
        view.setHeaderHidden(True)
        view.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)

        model = PluginLoadReportModel()
        view.setModel(model)

        frame_layout = QtWidgets.QVBoxLayout(frame)
        frame_layout.setContentsMargins(6, 6, 6, 6)
        frame_layout.addWidget(view, 1)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame, 1)

        view.expanded.connect(self._on_expand)

        self._view = view
        self._model = model
        self._widgets_by_filepath = {}

    def set_active(self, is_active):
        self._model.set_active(is_active)

    def set_report(self, report: PublishReport | None):
        self._widgets_by_filepath = {}
        self._model.set_report(report)

    def showEvent(self, event):
        super().showEvent(event)
        self._update_widgets_size_hints()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_widgets_size_hints()

    def _on_expand(self, index):
        for row in range(self._model.rowCount(index)):
            child_index = self._model.index(row, index.column(), index)
            self._create_widget(child_index)

    def _update_widgets_size_hints(self):
        for item in self._widgets_by_filepath.values():
            widget, index = item
            if not widget.isVisible():
                continue
            self._model.setData(
                index, widget.sizeHint(), QtCore.Qt.SizeHintRole
            )

    def _create_widget(self, index):
        if not index.data(IS_DETAIL_ITEM_ROLE):
            return

        filepath = index.data(FILEPATH_ROLE)
        if filepath in self._widgets_by_filepath:
            return

        widget = PluginLoadDetailWidget(
            filepath, index.data(TRACEBACK_ROLE), self
        )
        self._view.setIndexWidget(index, widget)
        self._widgets_by_filepath[filepath] = (widget, index)


class ZoomPlainText(QtWidgets.QPlainTextEdit):
    """Read-only text output which can be zoomed with Ctrl + mouse wheel.

    Uses 'QPlainTextEdit' because 'QTextEdit' cannot lay out documents
        taller than ~8.4 million pixels (Qt's 'QFIXED_MAX'), so the end
        of very long logs would not be rendered at all.
    """
    min_point_size = 1.0
    max_point_size = 200.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        anim_timer = QtCore.QTimer()
        anim_timer.setInterval(20)

        anim_timer.timeout.connect(self._scaling_callback)

        self._anim_timer = anim_timer
        self._scheduled_scalings = 0
        self._point_size = None
        self._loading_text: str | None = None

    def set_loading_text(self, text: str | None) -> None:
        """Show text over the output while its content is being loaded.

        Args:
            text (str | None): Text to show, or None to hide it.

        """
        if text == self._loading_text:
            return
        self._loading_text = text
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._loading_text:
            return
        viewport = self.viewport()
        # Dim the previous content which is replaced by the loaded one
        bg_color = QtGui.QColor(self.palette().color(QtGui.QPalette.Base))
        bg_color.setAlphaF(0.8)
        painter = QtGui.QPainter(viewport)
        painter.fillRect(viewport.rect(), bg_color)
        painter.setPen(self.palette().color(QtGui.QPalette.Text))
        painter.drawText(
            viewport.rect(), QtCore.Qt.AlignCenter, self._loading_text
        )
        painter.end()

    def wheelEvent(self, event):
        modifiers = QtWidgets.QApplication.keyboardModifiers()
        if modifiers != QtCore.Qt.ControlModifier:
            super().wheelEvent(event)
            return

        if hasattr(event, "angleDelta"):
            delta = event.angleDelta().y()
        else:
            delta = event.delta()
        degrees = float(delta) / 8
        steps = int(ceil(degrees / 5))
        self._scheduled_scalings += steps
        if (self._scheduled_scalings * steps < 0):
            self._scheduled_scalings = steps

        self._anim_timer.start()

    def _scaling_callback(self):
        if self._scheduled_scalings == 0:
            self._anim_timer.stop()
            return

        factor = 1.0 + (self._scheduled_scalings / 300)
        font = self.font()

        if self._point_size is None:
            point_size = font.pointSizeF()
        else:
            point_size = self._point_size

        point_size *= factor
        min_hit = False
        max_hit = False
        if point_size < self.min_point_size:
            point_size = self.min_point_size
            min_hit = True
        elif point_size > self.max_point_size:
            point_size = self.max_point_size
            max_hit = True

        self._point_size = point_size

        font.setPointSizeF(point_size)
        # Using 'self.setFont(font)' would not be propagated when stylesheets
        #   are applied on this widget
        self.setStyleSheet("font-size: {}pt".format(font.pointSize()))

        if (
            (max_hit and self._scheduled_scalings > 0)
            or (min_hit and self._scheduled_scalings < 0)
        ):
            self._scheduled_scalings = 0

        elif self._scheduled_scalings > 0:
            self._scheduled_scalings -= 1
        else:
            self._scheduled_scalings += 1


MATCH_BG_COLOR = QtGui.QColor(255, 213, 79)
MATCH_FG_COLOR = QtGui.QColor(0, 0, 0)
# Max characters kept before and after a match for the matches list
MATCH_CONTEXT_LENGTH = 200


@dataclass
class _LogMatch:
    """Search match in the logs document with the text around it."""
    # Search can find many matches, 'slots=True' of dataclass requires
    #   Python 3.10
    __slots__ = (
        "start", "end", "level", "before", "text", "after", "source"
    )

    start: int
    end: int
    level: str
    before: str
    text: str
    after: str
    source: str


def _iter_search_matches(
    text: str, search_text: str
) -> typing.Iterator[tuple[int, int]]:
    """Find caseless matches of the search text.

    Case folding can change length of the text (e.g. 'ß' -> 'ss'), so
        the matching is done on the folded text and the match ranges are
        mapped back to the original text.

    Args:
        text (str): Text to search in.
        search_text (str): Already casefolded text to search for.

    Yields:
        tuple[int, int]: Start and end of a match in the original text.

    """
    if not search_text:
        return
    folded_text = text.casefold()
    start = folded_text.find(search_text)
    if start == -1:
        return

    # Case folding never shortens a character, so the same length means
    #   the offsets are the same as in the original text
    original_indices = None
    if len(folded_text) != len(text):
        # Index of the original character for each folded character
        original_indices = [
            index
            for index, char in enumerate(text)
            for _ in char.casefold()
        ]

    while start != -1:
        end = start + len(search_text)
        if original_indices is None:
            yield start, end
        else:
            yield original_indices[start], original_indices[end - 1] + 1
        start = folded_text.find(search_text, end)


@lru_cache(maxsize=2 ** 16)
def _format_timestamp(created: float) -> str:
    """Format log timestamp, cached as logs are refreshed often."""
    return datetime.fromtimestamp(created).strftime("%Y/%m/%d %H:%M:%S ")


def _get_log_key(source: str, log: ReportLog) -> tuple:
    """Identify log by value, a loaded report has new log objects."""
    if log.type == "error":
        return source, log.type, log.created, log.traceback
    return source, log.type, log.created, log.levelname, log.message


def _is_scrolled_to_bottom(widget: QtWidgets.QPlainTextEdit) -> bool:
    scroll_bar = widget.verticalScrollBar()
    return scroll_bar.value() >= scroll_bar.maximum() - 1


@dataclass
class _LogEntry:
    """Log message in the logs document.

    Attributes:
        position (int): Document position of the start of the message.
        message (str): Log message.
        level (str): Log level of the message.
        source (str): Plugin and instance which logged the message.
        mapped (bool): Offsets in the message have to be mapped to
            document positions, as document counts some characters
            differently (e.g. characters outside of BMP or CRLF).

    """
    # There is an entry for each log message, 'slots=True' of dataclass
    #   requires Python 3.10
    __slots__ = ("position", "message", "level", "source", "mapped")

    position: int
    message: str
    level: str
    source: str
    mapped: bool

    def get_position(self, offset: int) -> int:
        """Document position of an offset in the message."""
        if not self.mapped:
            return self.position + offset
        text = self.message[:offset].replace("\r\n", "\n")
        return self.position + len(text.encode("utf-16-le")) // 2

    def iter_matches(self, search_text: str) -> typing.Iterator[_LogMatch]:
        """Find matches of the search text in the message.

        Args:
            search_text (str): Already casefolded text to search for.

        """
        message = self.message
        start = 0
        for match_start, match_end in _iter_search_matches(
            message, search_text
        ):
            # Matches may share a character expanded by case folding
            match_start = max(match_start, start)
            if match_start >= match_end:
                continue
            start = match_end
            # Text around the match on the same line
            before = message[
                max(0, match_start - MATCH_CONTEXT_LENGTH):match_start
            ].rpartition("\n")[2]
            after = message[
                match_end:match_end + MATCH_CONTEXT_LENGTH
            ].partition("\n")[0]
            yield _LogMatch(
                self.get_position(match_start),
                self.get_position(match_end),
                self.level,
                before,
                message[match_start:match_end],
                after,
                self.source,
            )


class _LogFiller:
    _color_mapping = (
        ("TRACEBACK", QtGui.QColor(255, 74, 74)),
        ("CRITICAL", QtGui.QColor(255, 79, 117)),
        ("ERROR", QtGui.QColor(255, 77, 88)),
        ("WARNING", QtGui.QColor(255, 186, 102)),
        ("INFO", QtGui.QColor(102, 171, 255)),
        ("DEBUG", QtGui.QColor(127, 140, 141)),
        ("", QtGui.QColor(127, 140, 141)),
        ("NOTSET", QtGui.QColor(127, 140, 141)),
    )

    def __init__(
        self,
        output_widget: QtWidgets.QPlainTextEdit,
        logs: list[tuple[str, ReportLog]],
        show_timestamp: bool,
    ) -> None:
        self.output_widget = output_widget
        self.show_timestamp = show_timestamp
        self.logs = logs
        # Messages with their positions in the document for searching
        self.entries: list[_LogEntry] = []
        self.first_line = True
        self.cursor: QtGui.QTextCursor | None = None
        # Do not use the widget's current char format, it is the format
        #   of the text at its cursor (e.g. a colored log level prefix)
        default_format = QtGui.QTextCharFormat()
        prefix_fmts = {}
        for key, color in self._color_mapping:
            fmt = QtGui.QTextCharFormat(default_format)
            fmt.setForeground(color)
            prefix_fmts[key] = fmt

        self.default_fmt = default_format
        self.prefix_fmts = prefix_fmts

    def _add_entry(
        self,
        message: str,
        timestamp: str = "",
        log_level: str = "",
        source: str = "",
    ) -> None:
        if not self.first_line:
            self.cursor.insertBlock()
        self.first_line = False
        if timestamp or log_level:
            fmt = self.prefix_fmts.get(log_level, self.default_fmt)
            self.cursor.insertText(
                f"{timestamp}{log_level}: ", fmt
            )
        position = self.cursor.position()
        self.cursor.insertText(message, self.default_fmt)
        self.entries.append(_LogEntry(
            position,
            message,
            log_level,
            source,
            self.cursor.position() - position != len(message),
        ))

    def iter_fill(
        self, keep_scroll: bool, follow: bool = False
    ) -> typing.Iterator[float]:
        """Fill the output widget with the logs.

        The current logs stay visible until the new document is filled.
            Yields after each log so the filling can be split into steps
            and stopped.

        Args:
            keep_scroll (bool): Keep the scroll position of the current
                logs, otherwise the new logs are shown from the top.
            follow (bool): Show the end of the new logs also when the
                current logs fit without scrolling.

        Yields:
            float: Progress of the filling from 0.0 to 1.0.

        """
        log_count = max(len(self.logs), 1)
        # Create copy of a document to avoid live updates in UI
        src_doc = self.output_widget.document()
        document = QtGui.QTextDocument(self.output_widget)
        document.setDefaultStyleSheet(src_doc.defaultStyleSheet())
        document.setDefaultFont(src_doc.defaultFont())
        document.setDefaultTextOption(
            QtGui.QTextOption(src_doc.defaultTextOption())
        )
        self.cursor = QtGui.QTextCursor(document)

        for index, (source, log) in enumerate(self.logs):
            self._add_log(source, log)
            yield (index + 1) / log_count

        # Plain text edit requires the plain text layout which, unlike the
        #   rich text layout, can handle documents of any height. Set it
        #   after filling, otherwise each insert would lay out its block.
        document.setDocumentLayout(
            QtWidgets.QPlainTextDocumentLayout(document)
        )
        output_widget = self.output_widget
        scroll_bar = output_widget.verticalScrollBar()
        at_bottom = (
            keep_scroll
            and (follow or scroll_bar.maximum() > 0)
            and _is_scrolled_to_bottom(output_widget)
        )
        scroll_value = scroll_bar.value() if keep_scroll else 0
        # Delete the previous logs, the widget deletes only the document
        #   it created itself
        old_document = output_widget.document()
        if old_document.parent() is not output_widget:
            old_document = None
        output_widget.setDocument(document)
        if old_document is not None:
            old_document.deleteLater()
        scroll_bar.setValue(
            scroll_bar.maximum() if at_bottom else scroll_value
        )

    def append(self, entries: list[_LogEntry]) -> None:
        """Append the logs to the current document of the output widget.

        Args:
            entries (list[_LogEntry]): Entries of the logs in the document,
                new entries are added to the list.

        """
        output_widget = self.output_widget
        at_bottom = _is_scrolled_to_bottom(output_widget)
        self.entries = entries
        self.first_line = output_widget.document().isEmpty()
        self.cursor = QtGui.QTextCursor(output_widget.document())
        self.cursor.movePosition(QtGui.QTextCursor.End)
        self.cursor.beginEditBlock()
        for source, log in self.logs:
            self._add_log(source, log)
        self.cursor.endEditBlock()
        if at_bottom:
            scroll_bar = output_widget.verticalScrollBar()
            scroll_bar.setValue(scroll_bar.maximum())

    def _add_log(self, source: str, log: ReportLog) -> None:
        timestamp = ""
        if self.show_timestamp and log.created is not None:
            timestamp = _format_timestamp(log.created)

        if log.type == "record":
            self._add_entry(log.message, timestamp, log.levelname, source)
            exc_info = log.exc_info
            if exc_info:
                self._add_entry(exc_info, source=source)

        elif log.type == "error":
            self._add_entry(log.traceback, timestamp, "TRACEBACK", source)


class _LogMatchesModel(QtCore.QAbstractListModel):
    """Search matches of the logs, the match is in 'UserRole' data.

    While the search is running the last row shows that, it has no match.
    """

    def __init__(self, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._matches: list[_LogMatch] = []
        # Start positions of the matches for searching by position
        self._match_starts: list[int] = []
        self._searching = False

    def get_matches(self) -> list[_LogMatch]:
        return self._matches

    def get_match_count(self) -> int:
        return len(self._matches)

    def get_matches_in_range(
        self, start: int, end: int, limit: int
    ) -> list[_LogMatch]:
        """Matches starting in the document range, sorted by position."""
        first = bisect.bisect_left(self._match_starts, start)
        last = bisect.bisect_right(self._match_starts, end)
        return self._matches[first:min(last, first + limit)]

    def set_matches(self, matches: list[_LogMatch]) -> None:
        self.beginResetModel()
        self._matches = list(matches)
        self._match_starts = [match.start for match in self._matches]
        self.endResetModel()

    def add_matches(self, matches: list[_LogMatch]) -> None:
        """Add matches found after the current ones."""
        if not matches:
            return
        count = len(self._matches)
        self.beginInsertRows(
            QtCore.QModelIndex(), count, count + len(matches) - 1
        )
        self._matches.extend(matches)
        self._match_starts.extend(match.start for match in matches)
        self.endInsertRows()

    def is_searching(self) -> bool:
        return self._searching

    def set_searching(self, searching: bool) -> None:
        if self._searching is searching:
            return
        row = len(self._matches)
        if searching:
            self.beginInsertRows(QtCore.QModelIndex(), row, row)
            self._searching = True
            self.endInsertRows()
        else:
            self.beginRemoveRows(QtCore.QModelIndex(), row, row)
            self._searching = False
            self.endRemoveRows()

    def rowCount(self, parent=QtCore.QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._matches) + int(self._searching)

    def flags(self, index):
        if index.row() >= len(self._matches):
            return QtCore.Qt.NoItemFlags
        return super().flags(index)

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self._matches):
            return None
        if role == QtCore.Qt.UserRole:
            return self._matches[index.row()]
        return None


class _LogMatchDelegate(QtWidgets.QStyledItemDelegate):
    """Draw a search match with the text around it and its source."""
    _level_colors = dict(_LogFiller._color_mapping)

    @staticmethod
    def row_height(metrics: QtGui.QFontMetrics) -> int:
        return metrics.height() + 8

    def sizeHint(self, option, index) -> QtCore.QSize:
        return QtCore.QSize(0, self.row_height(option.fontMetrics))

    def paint(self, painter, option, index) -> None:
        option = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        option.widget.style().drawPrimitive(
            QtWidgets.QStyle.PE_PanelItemViewItem,
            option,
            painter,
            option.widget,
        )
        match: _LogMatch | None = index.data(QtCore.Qt.UserRole)
        metrics = option.fontMetrics
        rect = option.rect.adjusted(8, 0, -8, 0)
        text_color = option.palette.color(QtGui.QPalette.Text)
        dimmed_color = QtGui.QColor(text_color)
        dimmed_color.setAlphaF(0.5)

        painter.save()
        painter.setFont(option.font)
        # Row after the matches while the search is running
        if match is None:
            painter.setPen(dimmed_color)
            painter.drawText(
                rect, QtCore.Qt.AlignCenter, "Searching..."
            )
            painter.restore()
            return
        # Log level on the left in the color it has in the logs
        painter.setPen(self._level_colors.get(match.level, dimmed_color))
        painter.drawText(
            rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, match.level
        )
        # Align the text after the common levels, longer ones push it
        rect.setLeft(rect.left() + max(
            metrics.horizontalAdvance("WARNING "),
            metrics.horizontalAdvance(f"{match.level} "),
        ))

        # Dimmed and slightly smaller source of the log on the right, sized
        #   in whole pixels as the hinted glyphs get cramped in between
        source_font = QtGui.QFont(option.font)
        source_font.setPixelSize(
            QtGui.QFontInfo(option.font).pixelSize() - 2
        )
        source_metrics = QtGui.QFontMetrics(source_font)
        source = source_metrics.elidedText(
            match.source, QtCore.Qt.ElideMiddle, rect.width() // 3
        )
        painter.setFont(source_font)
        painter.setPen(dimmed_color)
        painter.drawText(
            rect, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, source
        )
        painter.setFont(option.font)
        rect.setRight(
            rect.right() - source_metrics.horizontalAdvance(source) - 16
        )

        # Elide the text before the match so the match stays visible
        before = metrics.elidedText(
            match.before.lstrip(), QtCore.Qt.ElideLeft, rect.width() // 3
        )
        for text, is_match in (
            (before, False),
            (match.text, True),
            (match.after, False),
        ):
            text = metrics.elidedText(
                text, QtCore.Qt.ElideRight, rect.width()
            )
            text_rect = QtCore.QRect(rect)
            text_rect.setWidth(metrics.horizontalAdvance(text))
            painter.setPen(text_color)
            if is_match:
                painter.fillRect(
                    text_rect.adjusted(0, 3, 0, -3), MATCH_BG_COLOR
                )
                painter.setPen(MATCH_FG_COLOR)
            painter.drawText(
                text_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, text
            )
            rect.setLeft(text_rect.right() + 1)
        painter.restore()


class LogLevelsComboBox(MultiSelectionComboBox):
    """Log levels filter matching the logs search field.

    Nothing checked means all levels, so the placeholder is shown in the
    placeholder color of the search field, not dimmed.
    """
    _placeholder_color = None

    @classmethod
    def _get_placeholder_color(cls) -> QtGui.QColor:
        if cls._placeholder_color is None:
            style = get_ayon_style().model.get_style(
                "QLineEdit", AYLineEdit.Variants.Low.value, "base"
            )
            cls._placeholder_color = QtGui.QColor(
                style["placeholder-color"]
            )
        return cls._placeholder_color


class _LogMatchesView(QtWidgets.QListView):
    """List of search matches showing a placeholder when it is empty."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        model = self.model()
        if model is not None and model.rowCount():
            return
        color = QtGui.QColor(self.palette().color(QtGui.QPalette.Text))
        color.setAlphaF(0.5)
        painter = QtGui.QPainter(self.viewport())
        painter.setPen(color)
        painter.drawText(
            self.viewport().rect(), QtCore.Qt.AlignCenter, "No matches"
        )
        painter.end()


class DetailsWidget(QtWidgets.QWidget):
    # Max rows of the search matches list visible without scrolling
    max_visible_matches = 6
    # Max matches highlighted at once in the visible part of logs
    max_highlighted_matches = 2000

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)

        header_widget = QtWidgets.QWidget(self)

        search_field = AYLineEdit(
            parent=header_widget,
            variant=AYLineEdit.Variants.Low,
            name_id="PublishLogSearch",
        )
        search_field.setMinimumWidth(180)
        search_mode_btn = AYButton(
            parent=header_widget,
            variant=AYButton.Variants.Nav,
        )
        level_filter = LogLevelsComboBox(
            parent=header_widget,
            placeholder="Log levels (all)",
        )
        for label, value in (
            ("Debug", logging.DEBUG),
            ("Info", logging.INFO),
            ("Warning", logging.WARNING),
            ("Error", logging.ERROR),
            ("Critical", logging.CRITICAL),
        ):
            level_filter.addItem(label, value)
        level_filter.setMinimumWidth(150)
        level_filter.setToolTip("Filter logs by level")
        surrounding_lines = AYSpinBox(
            parent=header_widget,
            name_id="PublishLogSurroundingLines",
            minimum=0,
            maximum=99,
            value=0,
        )
        surrounding_lines.setToolTip(
            "Include this many log entries before and after each match"
        )

        # Replaces the surrounding lines field in search mode
        match_nav_widget = QtWidgets.QWidget(header_widget)
        prev_match_btn = AYButton(
            parent=match_nav_widget,
            variant=AYButton.Variants.Nav,
            icon="arrow_back",
            tooltip="Previous match (Shift+Enter)",
        )
        next_match_btn = AYButton(
            parent=match_nav_widget,
            variant=AYButton.Variants.Nav,
            icon="arrow_forward",
            tooltip="Next match (Enter)",
        )
        match_nav_layout = QtWidgets.QHBoxLayout(match_nav_widget)
        match_nav_layout.setContentsMargins(0, 0, 0, 0)
        match_nav_layout.setSpacing(0)
        match_nav_layout.addWidget(prev_match_btn, 0)
        match_nav_layout.addWidget(next_match_btn, 0)
        surrounding_lines.setFixedWidth(match_nav_widget.sizeHint().width())
        # Keep focus in the search field so its shortcuts remain usable
        for btn in (search_mode_btn, prev_match_btn, next_match_btn):
            btn.setFocusPolicy(QtCore.Qt.NoFocus)

        control_height = search_field.sizeHint().height()
        for widget in (
            search_field,
            level_filter,
            surrounding_lines,
        ):
            widget.setFixedHeight(control_height)

        timestamp_check = AYCheckBox(header_widget)
        timestamp_check.setChecked(True)
        timestamp_label = QtWidgets.QLabel("Show timestamps", header_widget)

        header_layout = QtWidgets.QHBoxLayout(header_widget)
        header_layout.setSpacing(6)
        header_layout.setContentsMargins(0, 0, 0, 0)
        search_layout = QtWidgets.QHBoxLayout()
        search_layout.setContentsMargins(0, 0, 0, 0)
        search_layout.setSpacing(2)
        search_layout.addWidget(search_mode_btn, 0)
        search_layout.addWidget(search_field, 1)
        search_layout.addWidget(surrounding_lines, 0)
        search_layout.addWidget(match_nav_widget, 0)

        header_layout.addWidget(level_filter, 0)
        header_layout.addLayout(search_layout, 1)
        header_layout.addWidget(timestamp_check, 0)
        header_layout.addWidget(timestamp_label, 0)

        # List of search matches, controlled from the search field
        matches_model = _LogMatchesModel(self)
        matches_view = _LogMatchesView(self)
        matches_view.setObjectName("PublishLogMatches")
        matches_view.setModel(matches_model)
        matches_view.setItemDelegate(_LogMatchDelegate(matches_view))
        matches_view.setUniformItemSizes(True)
        matches_view.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarAlwaysOff
        )
        matches_view.setFocusPolicy(QtCore.Qt.NoFocus)
        matches_view.setVisible(False)

        # Logs on dark background
        output_frame = AYFrame(self, variant=AYFrame.Variants.Low)
        output_widget = ZoomPlainText(output_frame)
        output_widget.setObjectName("PublishLogConsole")
        output_widget.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)
        output_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        output_widget.viewport().setAttribute(
            QtCore.Qt.WA_TranslucentBackground
        )

        output_layout = QtWidgets.QVBoxLayout(output_frame)
        output_layout.setContentsMargins(4, 4, 4, 4)
        output_layout.addWidget(output_widget, 1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(header_widget, 0)
        layout.addWidget(matches_view, 0)
        layout.addWidget(output_frame, 1)

        # Do not refresh the logs on each typed character
        search_timer = QtCore.QTimer(self)
        search_timer.setSingleShot(True)
        search_timer.setInterval(300)

        # Collect changes of report and filters into one refresh
        refresh_timer = QtCore.QTimer(self)
        refresh_timer.setSingleShot(True)
        refresh_timer.setInterval(0)
        refresh_timer.timeout.connect(self._update_logs)

        # Refresh of logs is done in steps to keep the UI responsive
        logs_job_timer = QtCore.QTimer(self)
        logs_job_timer.setSingleShot(True)
        logs_job_timer.setInterval(0)
        logs_job_timer.timeout.connect(self._on_logs_job_timer)

        # Only matches in the visible part of logs are highlighted
        highlight_timer = QtCore.QTimer(self)
        highlight_timer.setSingleShot(True)
        highlight_timer.setInterval(0)
        highlight_timer.timeout.connect(self._update_highlights)
        # Scrolling to text cursor does not always change the scrollbar
        output_widget.updateRequest.connect(lambda: highlight_timer.start())

        highlight_fmt = QtGui.QTextCharFormat()
        highlight_fmt.setBackground(MATCH_BG_COLOR)
        highlight_fmt.setForeground(MATCH_FG_COLOR)

        timestamp_check.stateChanged.connect(self._on_timestamp_check)
        search_field.textChanged.connect(lambda: search_timer.start())
        search_timer.timeout.connect(self._on_search_changed)
        search_field.returnPressed.connect(self._on_search_return)
        search_field.installEventFilter(self)
        matches_view.selectionModel().currentChanged.connect(
            self._on_match_changed
        )
        matches_view.clicked.connect(self._on_match_changed)
        matches_view.doubleClicked.connect(self._confirm_match)
        search_mode_btn.clicked.connect(self._on_search_mode_toggle)
        prev_match_btn.clicked.connect(lambda: self._go_to_match(-1))
        next_match_btn.clicked.connect(lambda: self._go_to_match(1))
        level_filter.value_changed.connect(self._on_level_filter_changed)
        surrounding_lines.valueChanged.connect(
            self._on_surrounding_lines_changed
        )

        self._is_active: bool = True
        self._need_refresh: bool = False
        # Only new logs are added when report changed but filters did not
        self._can_append: bool = False
        self._follow_logs: bool = False
        self._scroll_to_traceback: bool = False
        # Keys of logs in the document to find the new logs
        self._log_keys: list[tuple] = []
        self._refresh_timer = refresh_timer
        self._logs_job_timer = logs_job_timer
        # Job yields progress of loading the logs, or None
        self._logs_job: typing.Iterator[float | None] | None = None
        # Refresh of logs, the search waits for it
        self._logs_job_is_refresh = False
        self._highlight_timer = highlight_timer
        self._highlight_fmt = highlight_fmt
        # Visible range and matches of the current highlights
        self._highlight_state: tuple[int, int, int, int] | None = None
        # Messages in the logs document
        self._log_entries: list[_LogEntry] = []
        # Rows of the matches list visible without scrolling
        self._matches_view_rows = 0

        self._timestamp_check = timestamp_check
        self._search_field = search_field
        self._search_mode_btn = search_mode_btn
        self._level_filter_widget = level_filter
        self._surrounding_lines = surrounding_lines
        self._match_nav_widget = match_nav_widget
        self._matches_model = matches_model
        self._matches_view = matches_view
        self._output_widget: ZoomPlainText = output_widget
        self._report_item: PublishReport | None = None
        self._instance_filter: set[str] = set()
        self._plugin_filter: set[str] = set()
        self._level_filter: set[int] = set()
        self._search_text = ""
        self._surrounding_line_count = 0

        self._set_search_mode(True)

    def eventFilter(self, obj, event) -> bool:
        """Control the search matches list from the search field."""
        if obj is not self._search_field:
            return super().eventFilter(obj, event)

        event_type = event.type()
        if event_type == QtCore.QEvent.FocusIn:
            self._update_matches_view()

        elif (
            event_type == QtCore.QEvent.FocusOut
            and event.reason() not in (
                QtCore.Qt.ActiveWindowFocusReason,
                QtCore.Qt.PopupFocusReason,
            )
        ):
            # The matches list does not take focus, any other widget does
            self._matches_view.hide()

        elif event_type == QtCore.QEvent.KeyPress:
            key = event.key()
            if key == QtCore.Qt.Key_Escape and self._matches_view.isVisible():
                self._matches_view.hide()
                return True
            if (
                key in (
                    QtCore.Qt.Key_Up,
                    QtCore.Qt.Key_Down,
                    QtCore.Qt.Key_PageUp,
                    QtCore.Qt.Key_PageDown,
                )
                and self._can_show_matches()
            ):
                self._update_matches_view()
                if self._matches_model.rowCount():
                    QtWidgets.QApplication.sendEvent(
                        self._matches_view, event
                    )
                return True
        return super().eventFilter(obj, event)

    def _request_refresh(self, can_append: bool = False) -> None:
        if not self._need_refresh:
            self._can_append = can_append
        elif not can_append:
            self._can_append = False
        self._need_refresh = True
        self._refresh_timer.start()

    def _on_timestamp_check(self) -> None:
        self._request_refresh()

    def _set_search_mode(self, search_mode: bool) -> None:
        """Switch between filtering the logs and searching through them."""
        self._search_mode = search_mode
        mode, other_mode = "Filter", "search"
        if search_mode:
            mode, other_mode = "Search", "filter"
        self._search_field.setPlaceholderText(f"{mode} logs...")
        self._search_mode_btn.set_icon(
            "search" if search_mode else "filter_alt"
        )
        self._search_mode_btn.setToolTip(f"Switch to {other_mode}")
        self._surrounding_lines.setVisible(not search_mode)
        self._match_nav_widget.setVisible(search_mode)
        self._request_refresh()

    def _on_search_mode_toggle(self) -> None:
        self._set_search_mode(not self._search_mode)

    def _on_search_return(self) -> None:
        if not self._search_mode:
            return
        # Confirm the match that is selected in the matches list
        if self._matches_view.isVisible():
            if self._matches_model.rowCount():
                self._confirm_match()
            return
        modifiers = QtWidgets.QApplication.keyboardModifiers()
        self._go_to_match(-1 if modifiers & QtCore.Qt.ShiftModifier else 1)

    def _confirm_match(self) -> None:
        """Hide the matches list and move focus to the logs output."""
        self._matches_view.hide()
        self._output_widget.setFocus(QtCore.Qt.OtherFocusReason)

    def _go_to_match(self, step: int) -> None:
        count = self._matches_model.get_match_count()
        if not count:
            return
        row = self._matches_view.currentIndex().row()
        if 0 <= row < count:
            row = (row + step) % count
        else:
            row = 0 if step > 0 else count - 1
        self._matches_view.setCurrentIndex(self._matches_model.index(row))

    def _on_match_changed(self, index: QtCore.QModelIndex) -> None:
        match: _LogMatch | None = index.data(QtCore.Qt.UserRole)
        if match is None:
            return
        cursor = self._output_widget.textCursor()
        cursor.setPosition(match.start)
        cursor.setPosition(match.end, QtGui.QTextCursor.KeepAnchor)
        self._output_widget.setTextCursor(cursor)
        self._output_widget.ensureCursorVisible()

    def _add_matches(self, matches: list[_LogMatch]) -> None:
        if not matches:
            return
        is_first = not self._matches_model.get_match_count()
        self._matches_model.add_matches(matches)
        self._update_matches_view()
        if is_first and self._search_mode:
            self._go_to_match(1)
        self._highlight_timer.start()

    def _update_highlights(self) -> None:
        """Highlight the search matches in the visible part of logs."""
        output_widget = self._output_widget
        match_count = self._matches_model.get_match_count()
        start = end = 0
        if match_count:
            viewport = output_widget.viewport()
            first_block = output_widget.firstVisibleBlock()
            last_block = output_widget.cursorForPosition(
                QtCore.QPoint(viewport.width(), viewport.height())
            ).block()
            start = first_block.position()
            end = last_block.position() + last_block.length()

        # Setting the highlights requests update of the widget again
        state = (id(output_widget.document()), match_count, start, end)
        if state == self._highlight_state:
            return
        self._highlight_state = state

        selections = []
        if match_count:
            matches = self._matches_model.get_matches_in_range(
                start, end, self.max_highlighted_matches
            )
            document = output_widget.document()
            for match in matches:
                cursor = QtGui.QTextCursor(document)
                cursor.setPosition(match.start)
                cursor.setPosition(match.end, QtGui.QTextCursor.KeepAnchor)
                selection = QtWidgets.QTextEdit.ExtraSelection()
                selection.cursor = cursor
                selection.format = self._highlight_fmt
                selections.append(selection)
        output_widget.setExtraSelections(selections)

    def _can_show_matches(self) -> bool:
        return bool(
            self._search_mode
            and self._search_text
            and self._search_field.hasFocus()
        )

    def _update_matches_view(self) -> None:
        """Show the matches list only while searching in the search field."""
        view = self._matches_view
        if not self._can_show_matches():
            view.hide()
            self._matches_view_rows = 0
            return
        # Keep one row for the 'No matches' placeholder
        rows = min(
            max(self._matches_model.rowCount(), 1),
            self.max_visible_matches,
        )
        # Do not shrink the list until all matches are found, it would
        #   jump on each change of the search text
        if self._matches_model.is_searching():
            rows = max(rows, self._matches_view_rows)
        self._matches_view_rows = rows
        row_height = _LogMatchDelegate.row_height(view.fontMetrics())
        view.setFixedHeight(rows * row_height + 2 * view.frameWidth())
        view.show()

    def _on_search_changed(self) -> None:
        search_text = self._search_field.text().strip().casefold()
        if search_text == self._search_text:
            return
        self._search_text = search_text
        # Filter mode shows only the matching logs
        if not self._search_mode:
            self._request_refresh()
            return

        # Running refresh of logs searches the new logs when it is done
        if self._logs_job is not None and self._logs_job_is_refresh:
            return
        self._start_logs_job(self._iter_search(), is_refresh=False)

    def _on_level_filter_changed(self) -> None:
        self._level_filter = set(self._level_filter_widget.value())
        self._request_refresh()

    def _on_surrounding_lines_changed(self, value: int) -> None:
        self._surrounding_line_count = value
        self._request_refresh()

    def clear(self) -> None:
        self._logs_job = None
        self._log_entries = []
        self._log_keys = []
        self._output_widget.set_loading_text(None)
        self._output_widget.setPlainText("")

    def set_active(self, is_active: bool) -> None:
        if self._is_active is is_active:
            return
        self._is_active = is_active
        # Continue the refresh which was paused while inactive
        if is_active and self._logs_job is not None:
            self._logs_job_timer.start()
        self._update_logs()

    def set_report(
        self, report: PublishReport | None, follow_logs: bool = False
    ) -> None:
        """Set report, filters are kept.

        Logs of a report of the same publishing which only has more logs
            are added to the end, without loading the logs again.

        Args:
            report (PublishReport | None): Report to show.
            follow_logs (bool): Show the newest logs, unless the logs were
                scrolled up. Used while publishing.

        """
        self._report_item = report
        self._follow_logs = follow_logs
        self._request_refresh(can_append=True)

    def show_traceback(self) -> None:
        """Load the logs again and scroll to the last traceback."""
        self._scroll_to_traceback = True
        self._request_refresh()

    def set_plugin_filter(self, plugin_filter: set[str]) -> None:
        if plugin_filter == self._plugin_filter:
            return
        self._plugin_filter = plugin_filter
        self._request_refresh()

    def set_instance_filter(self, instance_filter: set[str]) -> None:
        if instance_filter == self._instance_filter:
            return
        self._instance_filter = instance_filter
        self._request_refresh()

    def _update_logs(self) -> None:
        if not self._is_active or not self._need_refresh:
            return
        # New logs are added when the running job is done, restarting it
        #   on each report update would not show any logs during publishing
        #   and would lose matches of a running search
        if self._can_append and self._logs_job is not None:
            return
        self._need_refresh = False
        self._refresh_timer.stop()
        can_append = self._can_append

        report = self._report_item
        if report is None:
            self._logs_job = None
            self._log_entries = []
            self._log_keys = []
            self._matches_model.set_matches([])
            self._matches_model.set_searching(False)
            self._update_matches_view()
            self._update_highlights()
            self._output_widget.set_loading_text(None)
            self._output_widget.setPlainText("")
            return

        # Replace the job in progress, it is for outdated filters
        self._start_logs_job(
            self._iter_update_logs(report, can_append), is_refresh=True
        )

    def _start_logs_job(
        self, job: typing.Iterator[float | None], is_refresh: bool
    ) -> None:
        self._logs_job = job
        self._logs_job_is_refresh = is_refresh
        self._logs_job_timer.start()

    def _on_logs_job_timer(self) -> None:
        """Run the job for a short time and continue later."""
        job = self._logs_job
        if job is None or not self._is_active:
            return
        # Process input events often enough to keep typing smooth
        end_time = time.perf_counter() + 0.03
        progress = None
        try:
            while time.perf_counter() < end_time:
                value = next(job)
                if value is not None:
                    progress = value
        except StopIteration:
            if self._logs_job is job:
                self._logs_job = None
            if self._need_refresh:
                self._refresh_timer.start()
            return

        # Logs loaded in one step are shown without the loading text
        if self._logs_job_is_refresh and progress is not None:
            self._output_widget.set_loading_text(
                f"Loading logs... {int(progress * 100)}%"
            )
        self._logs_job_timer.start()

    def _iter_search(self) -> typing.Iterator[None]:
        """Search the logs, found matches are shown during the search."""
        search_text = self._search_text
        self._matches_model.set_matches([])
        self._matches_model.set_searching(bool(search_text))
        self._update_matches_view()
        self._update_highlights()
        if not search_text:
            return

        found = []
        last_add_time = time.perf_counter()
        for entry in self._log_entries:
            found.extend(entry.iter_matches(search_text))
            # Do not update the matches list too often
            if found and time.perf_counter() - last_add_time > 0.1:
                self._add_matches(found)
                found = []
                last_add_time = time.perf_counter()
            yield

        self._add_matches(found)
        self._matches_model.set_searching(False)
        self._update_matches_view()

    def _iter_update_logs(
        self, report: PublishReport, can_append: bool
    ) -> typing.Iterator[float | None]:
        # Logs with their source: the plugin and the instance if it has one
        plugin_labels = {
            plugin.id: plugin.label for plugin in report.plugins_info
        }
        instance_labels = {
            instance_id: f" | {instance.label or 'No label'}"
            for instance_id, instance in report.instances_by_id.items()
        }
        filtered_logs = []
        for plugin_id, instance_id, log in report.iter_logs(
            plugin_ids_filter=self._plugin_filter or None,
            instance_ids_filter=self._instance_filter or None,
        ):
            if not self._level_filter or self._log_matches_level(log):
                filtered_logs.append((
                    plugin_labels.get(plugin_id, "")
                    + instance_labels.get(instance_id, ""),
                    log,
                ))
            yield

        if self._search_text and not self._search_mode:
            matching_indices = set()
            for index, (_, log) in enumerate(filtered_logs):
                if self._log_matches_search(log):
                    matching_indices.add(index)
                yield
            if self._surrounding_line_count:
                matching_indices = {
                    context_index
                    for index in matching_indices
                    for context_index in range(
                        max(0, index - self._surrounding_line_count),
                        min(
                            len(filtered_logs),
                            index + self._surrounding_line_count + 1,
                        ),
                    )
                }
            filtered_logs = [
                item
                for index, item in enumerate(filtered_logs)
                if index in matching_indices
            ]

        log_keys = [_get_log_key(source, log) for source, log in filtered_logs]
        show_timestamp = self._timestamp_check.isChecked()
        old_keys = self._log_keys
        # Many new logs are loaded in steps like all logs
        if (
            can_append
            and old_keys
            and len(old_keys) <= len(log_keys) <= len(old_keys) + 1000
            and log_keys[:len(old_keys)] == old_keys
        ):
            entry_count = len(self._log_entries)
            filler = _LogFiller(
                self._output_widget,
                filtered_logs[len(old_keys):],
                show_timestamp,
            )
            filler.append(self._log_entries)
            self._log_keys = log_keys
            self._output_widget.set_loading_text(None)
            self._logs_job_is_refresh = False
            # Search only in the new logs
            if self._search_text and self._search_mode:
                self._add_matches([
                    match
                    for entry in self._log_entries[entry_count:]
                    for match in entry.iter_matches(self._search_text)
                ])
            return

        filler = _LogFiller(
            self._output_widget,
            filtered_logs,
            show_timestamp,
        )
        yield from filler.iter_fill(
            keep_scroll=can_append, follow=self._follow_logs
        )
        self._log_entries = filler.entries
        self._log_keys = log_keys
        self._output_widget.set_loading_text(None)
        # Pending refresh fills the logs again and resets the scroll
        if self._scroll_to_traceback and not self._need_refresh:
            self._scroll_to_traceback = False
            self._scroll_to_last_traceback()
        # Search in the new logs, changes of search text do not have to
        #   wait for the refresh anymore
        self._logs_job_is_refresh = False
        yield from self._iter_search()

    def _scroll_to_last_traceback(self) -> None:
        for entry in reversed(self._log_entries):
            if entry.level == "TRACEBACK":
                break
        else:
            return
        block = self._output_widget.document().findBlock(entry.position)
        # Keep the log line before the traceback visible
        self._output_widget.verticalScrollBar().setValue(
            max(0, block.firstLineNumber() - 1)
        )

    def _log_matches_search(self, log: ReportLog) -> bool:
        if log.type == "record":
            searchable_texts = (log.message, log.exc_info)
        elif log.type == "error":
            searchable_texts = (log.traceback,)
        else:
            return False
        # Use the same matching as the search in '_LogEntry.iter_matches'
        return any(
            next(_iter_search_matches(text, self._search_text), None)
            for text in searchable_texts
            if text
        )

    def _log_matches_level(self, log: ReportLog) -> bool:
        # Traceback entries are stored as exceptions without a logging level,
        # so they are treated as ERROR entries for level filtering.
        filter_level = (
            logging.ERROR if log.type == "error" else log.levelno
        )
        return filter_level in self._level_filter


class PluginDetailsWidget(QtWidgets.QWidget):
    def __init__(
        self,
        plugin_info: PublishPluginReportInfo,
        process_time: float,
        parent: QtWidgets.QWidget,
    ):
        super().__init__(parent)

        content_widget = AYFrame(self, variant=AYFrame.Variants.Low)
        content_widget.setObjectName("PluginDetailsContent")

        plugin_label_widget = QtWidgets.QLabel(content_widget)
        plugin_label_widget.setObjectName("PluginLabel")

        plugin_doc_widget = QtWidgets.QLabel(content_widget)
        plugin_doc_widget.setWordWrap(True)

        form_separator = SeparatorWidget(parent=content_widget)

        plugin_class_label = QtWidgets.QLabel("Class:")
        plugin_class_widget = QtWidgets.QLabel(content_widget)

        plugin_order_label = QtWidgets.QLabel("Order:")
        plugin_order_widget = QtWidgets.QLabel(content_widget)

        plugin_families_label = QtWidgets.QLabel("Families:")
        plugin_families_widget = QtWidgets.QLabel(content_widget)
        plugin_families_widget.setWordWrap(True)

        plugin_path_label = QtWidgets.QLabel("File Path:")
        plugin_path_widget = ElideLabel(content_widget)
        plugin_path_widget.set_elide_mode(QtCore.Qt.ElideLeft)

        plugin_time_label = QtWidgets.QLabel("Time:")
        plugin_time_widget = QtWidgets.QLabel(content_widget)

        # Set interaction flags
        for label_widget in (
            plugin_label_widget,
            plugin_doc_widget,
            plugin_class_widget,
            plugin_order_widget,
            plugin_families_widget,
            plugin_time_widget,
        ):
            label_widget.setTextInteractionFlags(
                QtCore.Qt.TextBrowserInteraction
            )

        # Change style of form labels
        for label_widget in (
            plugin_class_label,
            plugin_order_label,
            plugin_families_label,
            plugin_path_label,
            plugin_time_label,
        ):
            label_widget.setObjectName("PluginFormLabel")

        plugin_label = plugin_info.label or plugin_info.name
        if plugin_info.plugin_type:
            plugin_label += " ({})".format(
                plugin_info.plugin_type.capitalize()
            )

        time_label = "Not started"
        if plugin_info.passed:
            time_label = get_pretty_milliseconds(process_time)
        elif plugin_info.skipped:
            time_label = "Skipped plugin"

        families = "N/A"
        if plugin_info.families:
            families = ", ".join(plugin_info.families)

        order = "N/A"
        if plugin_info.order is not None:
            order = str(plugin_info.order)

        plugin_label_widget.setText(plugin_label)
        plugin_doc_widget.setText(plugin_info.docstring or "N/A")
        plugin_class_widget.setText(plugin_info.name or "N/A")
        plugin_order_widget.setText(order)
        plugin_families_widget.setText(families)
        plugin_path_widget.setText(plugin_info.filepath or "N/A")
        plugin_path_widget.setToolTip(plugin_info.filepath or "")
        plugin_time_widget.setText(time_label)

        content_layout = QtWidgets.QGridLayout(content_widget)
        content_layout.setHorizontalSpacing(6)
        content_layout.setVerticalSpacing(6)
        content_layout.setContentsMargins(8, 8, 8, 8)
        content_layout.setColumnStretch(0, 0)
        content_layout.setColumnStretch(1, 1)
        row = 0

        content_layout.addWidget(plugin_label_widget, row, 0, 1, 2)
        row += 1

        # Hide docstring if it is empty
        if plugin_info.docstring:
            content_layout.addWidget(plugin_doc_widget, row, 0, 1, 2)
            row += 1
        else:
            plugin_doc_widget.setVisible(False)

        content_layout.addWidget(form_separator, row, 0, 1, 2)
        row += 1

        for label_widget, value_widget in (
            (plugin_class_label, plugin_class_widget),
            (plugin_order_label, plugin_order_widget),
            (plugin_families_label, plugin_families_widget),
            (plugin_path_label, plugin_path_widget),
            (plugin_time_label, plugin_time_widget),
        ):
            content_layout.addWidget(label_widget, row, 0)
            content_layout.addWidget(value_widget, row, 1)
            row += 1

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(content_widget, 0)


class PluginsDetailsWidget(QtWidgets.QWidget):
    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)

        scroll_area = QtWidgets.QScrollArea(self)
        scroll_area.setWidgetResizable(True)

        scroll_content_widget = QtWidgets.QWidget(scroll_area)

        scroll_area.setWidget(scroll_content_widget)

        empty_label = QtWidgets.QLabel(
            "<br/><br/>Select plugins to view more information...",
            scroll_content_widget
        )
        empty_label.setAlignment(QtCore.Qt.AlignCenter)

        content_widget = QtWidgets.QWidget(scroll_content_widget)

        content_layout = QtWidgets.QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(10)

        scroll_content_layout = QtWidgets.QVBoxLayout(scroll_content_widget)
        scroll_content_layout.setSpacing(6)
        scroll_content_layout.setContentsMargins(0, 0, 0, 0)
        scroll_content_layout.addWidget(empty_label, 0)
        scroll_content_layout.addWidget(content_widget, 0)
        scroll_content_layout.addStretch(1)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(scroll_area, 1)

        content_widget.setVisible(False)

        self._scroll_area = scroll_area
        self._empty_label = empty_label
        self._content_layout = content_layout
        self._content_widget = content_widget

        self._widgets_by_plugin_id = {}
        self._stretch_item_index = 0

        self._is_active: bool = True
        self._need_refresh: bool = False

        self._report_item: PublishReport | None = None
        self._plugin_filter: set[str] = set()

    def set_active(self, is_active: bool) -> None:
        if self._is_active is is_active:
            return
        self._is_active = is_active
        self._update_widgets()

    def set_plugin_filter(self, plugin_filter: set[str]) -> None:
        if plugin_filter == self._plugin_filter:
            return

        self._plugin_filter = plugin_filter
        self._need_refresh = True
        self._update_widgets()

    def set_report(self, report):
        self._need_refresh = True
        self._report_item = report
        self._update_widgets()

    def _clear_widgets(self) -> None:
        # Clear layout and clear widgets
        self._widgets_by_plugin_id.clear()
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setVisible(False)
                widget.deleteLater()

    def _update_widgets(self):
        if not self._is_active or not self._need_refresh:
            return

        self._need_refresh = False

        scroll_bar = self._scroll_area.verticalScrollBar()
        scroll_value = scroll_bar.value()
        # Hide content widget before updating
        # - add widgets to layout can happen without recalculating
        #   the layout and widget size hints
        self._content_widget.setVisible(False)

        self._clear_widgets()
        if self._report_item is None:
            self._empty_label.setVisible(True)
            return

        # Widgets are created only for selected plugins
        for plugin_info in self._report_item.plugins_info:
            if plugin_info.id not in self._plugin_filter:
                continue
            process_time = 0.0
            for process_report in plugin_info.process_reports:
                process_time += process_report.process_time
            widget = PluginDetailsWidget(
                plugin_info,
                process_time,
                self._content_widget
            )
            self._widgets_by_plugin_id[plugin_info.id] = widget
            self._content_layout.addWidget(widget, 0)

        any_visible = bool(self._widgets_by_plugin_id)
        self._content_widget.setVisible(any_visible)
        self._empty_label.setVisible(not any_visible)
        # Keep position when the report is refreshed during publishing
        QtCore.QTimer.singleShot(0, lambda: scroll_bar.setValue(scroll_value))


class DeselectableTreeView(QtWidgets.QTreeView):
    """A tree view that deselects on clicking on an empty area in the view"""

    def mousePressEvent(self, event):
        index = self.indexAt(event.pos())
        clear_selection = False
        if not index.isValid():
            modifiers = QtWidgets.QApplication.keyboardModifiers()
            if modifiers == QtCore.Qt.ShiftModifier:
                return
            elif modifiers == QtCore.Qt.ControlModifier:
                return
            clear_selection = True
        else:
            indexes = self.selectedIndexes()
            if len(indexes) == 1 and index in indexes:
                clear_selection = True

        if clear_selection:
            # clear the selection
            self.clearSelection()
            # clear the current index
            self.setCurrentIndex(QtCore.QModelIndex())
            event.accept()
            return

        QtWidgets.QTreeView.mousePressEvent(self, event)


class DetailsPopup(QtWidgets.QDialog):
    closed = QtCore.Signal()

    def __init__(self, parent, center_widget):
        super().__init__(parent)
        self.setWindowTitle("Report Details")
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(11, 11, 11, 11)
        layout.setSpacing(6)

        self._center_widget = center_widget
        self._first_show = True
        self._layout = layout

    def showEvent(self, event):
        layout = self.layout()
        cw_size = self._center_widget.size()
        layout.insertWidget(0, self._center_widget)
        if self._first_show:
            self._first_show = False
            self.resize(
                max(cw_size.width(), 700),
                max(cw_size.height(), 400)
            )
        super().showEvent(event)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()


class PublishReportViewerWidget(QtWidgets.QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)

        instances_model = InstancesModel()
        instances_proxy = InstanceProxyModel()
        instances_proxy.setSourceModel(instances_model)

        plugins_model = PluginsModel()
        plugins_proxy = PluginProxyModel()
        plugins_proxy.setSourceModel(plugins_model)

        instances_widget = QtWidgets.QWidget(self)

        removed_instances_widget = QtWidgets.QWidget(instances_widget)
        removed_instances_check = AYCheckBox(removed_instances_widget)
        removed_instances_check.setChecked(instances_proxy.ignore_removed)
        removed_instances_label = QtWidgets.QLabel(
            "Hide removed instances", removed_instances_widget
        )

        removed_instances_layout = QtWidgets.QHBoxLayout(
            removed_instances_widget
        )
        removed_instances_layout.setSpacing(6)
        removed_instances_layout.setContentsMargins(4, 0, 4, 0)
        removed_instances_layout.addWidget(removed_instances_check, 0)
        removed_instances_layout.addWidget(removed_instances_label, 1)

        instances_view = DeselectableTreeView(self)
        instances_view.setObjectName("PublishDetailViews")
        instances_view.setModel(instances_proxy)
        instances_view.setIndentation(0)
        instances_view.setHeaderHidden(True)
        instances_view.setEditTriggers(
            QtWidgets.QAbstractItemView.NoEditTriggers)
        instances_view.setSelectionMode(
            QtWidgets.QAbstractItemView.ExtendedSelection)
        instances_view.setExpandsOnDoubleClick(False)

        instances_delegate = GroupItemDelegate(instances_view)
        instances_view.setItemDelegate(instances_delegate)

        plugins_widget = QtWidgets.QWidget(self)

        skipped_plugins_widget = QtWidgets.QWidget(plugins_widget)
        skipped_plugins_check = AYCheckBox(skipped_plugins_widget)
        skipped_plugins_check.setChecked(plugins_proxy.ignore_skipped)
        skipped_plugins_label = QtWidgets.QLabel(
            "Hide skipped plugins", skipped_plugins_widget
        )

        skipped_plugins_layout = QtWidgets.QHBoxLayout(
            skipped_plugins_widget
        )
        skipped_plugins_layout.setSpacing(6)
        skipped_plugins_layout.setContentsMargins(4, 0, 4, 0)
        skipped_plugins_layout.addWidget(skipped_plugins_check, 0)
        skipped_plugins_layout.addWidget(skipped_plugins_label, 1)

        plugins_view = DeselectableTreeView(self)
        plugins_view.setObjectName("PublishDetailViews")
        plugins_view.setModel(plugins_proxy)
        plugins_view.setIndentation(0)
        plugins_view.setHeaderHidden(True)
        plugins_view.setSelectionMode(
            QtWidgets.QAbstractItemView.ExtendedSelection)
        plugins_view.setEditTriggers(
            QtWidgets.QAbstractItemView.NoEditTriggers)
        plugins_view.setExpandsOnDoubleClick(False)

        plugins_delegate = GroupItemDelegate(plugins_view)
        plugins_view.setItemDelegate(plugins_delegate)

        details_widget = QtWidgets.QWidget(self)
        # Tabs and their content, moved to the popup and back
        details_tab_widget = QtWidgets.QWidget(details_widget)

        details_tabs = AYTabBar(details_tab_widget)
        details_tabs.add_tab("Logs", "logs", icon="subject")
        details_tabs.add_tab("Plugin details", "plugins", icon="extension")
        details_tabs.add_tab("Crashed plugins", "crashed", icon="error")

        details_popup_btn = AYButton(
            details_tab_widget,
            variant=AYButton.Variants.Nav,
            icon="open_in_new",
            tooltip="Open in separate window",
        )
        details_tabs.add_corner_widget(details_popup_btn)

        details_stack = QtWidgets.QStackedWidget(details_tab_widget)

        details_tab_layout = QtWidgets.QVBoxLayout(details_tab_widget)
        details_tab_layout.setSpacing(8)
        details_tab_layout.setContentsMargins(0, 0, 0, 0)
        details_tab_layout.addWidget(details_tabs, 0)
        details_tab_layout.addWidget(details_stack, 1)

        details_layout = QtWidgets.QVBoxLayout(details_widget)
        details_layout.setSpacing(0)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.addWidget(details_tab_widget, 1)

        details_popup = DetailsPopup(self, details_tab_widget)

        logs_text_widget = DetailsWidget(details_stack)
        plugin_load_report_widget = PluginLoadReportWidget(details_stack)
        plugins_details_widget = PluginsDetailsWidget(details_stack)

        plugin_load_report_widget.set_active(False)
        plugins_details_widget.set_active(False)

        details_stack.addWidget(logs_text_widget)
        details_stack.addWidget(plugins_details_widget)
        details_stack.addWidget(plugin_load_report_widget)

        instances_frame = AYFrame(
            instances_widget, variant=AYFrame.Variants.Low
        )
        removed_instances_widget.setParent(instances_frame)
        instances_view.setParent(instances_frame)
        instances_frame_layout = QtWidgets.QVBoxLayout(instances_frame)
        instances_frame_layout.setContentsMargins(6, 8, 6, 6)
        instances_frame_layout.setSpacing(6)
        instances_frame_layout.addWidget(removed_instances_widget, 0)
        instances_frame_layout.addWidget(instances_view, 1)

        instances_layout = QtWidgets.QVBoxLayout(instances_widget)
        instances_layout.setSpacing(0)
        instances_layout.setContentsMargins(0, 0, 0, 0)
        instances_layout.addWidget(instances_frame, 1)

        plugins_frame = AYFrame(plugins_widget, variant=AYFrame.Variants.Low)
        skipped_plugins_widget.setParent(plugins_frame)
        plugins_view.setParent(plugins_frame)
        plugins_frame_layout = QtWidgets.QVBoxLayout(plugins_frame)
        plugins_frame_layout.setContentsMargins(6, 8, 6, 6)
        plugins_frame_layout.setSpacing(6)
        plugins_frame_layout.addWidget(skipped_plugins_widget, 0)
        plugins_frame_layout.addWidget(plugins_view, 1)

        plugins_layout = QtWidgets.QVBoxLayout(plugins_widget)
        plugins_layout.setSpacing(0)
        plugins_layout.setContentsMargins(0, 0, 0, 0)
        plugins_layout.addWidget(plugins_frame, 1)

        splitter = QtWidgets.QSplitter(self)
        splitter.setHandleWidth(2)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(instances_widget)
        splitter.addWidget(plugins_widget)
        splitter.addWidget(details_widget)
        splitter.setStretchFactor(2, 1)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter, 1)

        details_tabs.tab_changed.connect(self._on_tab_change)
        instances_view.selectionModel().selectionChanged.connect(
            self._on_instance_change
        )
        instances_view.clicked.connect(self._on_instance_view_clicked)
        plugins_view.clicked.connect(self._on_plugin_view_clicked)
        plugins_view.selectionModel().selectionChanged.connect(
            self._on_plugin_change
        )
        for view in (instances_view, plugins_view):
            view.expanded.connect(self._on_group_expand_change)
            view.collapsed.connect(self._on_group_expand_change)

        skipped_plugins_check.stateChanged.connect(
            self._on_skipped_plugin_check
        )
        removed_instances_check.stateChanged.connect(
            self._on_removed_instances_check
        )
        details_popup_btn.clicked.connect(self._on_details_popup)
        details_popup.closed.connect(self._on_popup_close)

        self._ignore_selection_changes = False
        self._report_item = None
        # Selection and collapsed groups chosen by user, kept when items
        #   are not in a report, e.g. instances before collection
        self._selected_instance_keys: set[str] = set()
        self._selected_plugin_names: set[str] = set()
        self._collapsed_group_ids: set[str] = set()
        self._details_popup_btn = details_popup_btn
        self._logs_text_widget = logs_text_widget
        self._plugin_load_report_widget = plugin_load_report_widget
        self._plugins_details_widget = plugins_details_widget

        self._removed_instances_check = removed_instances_check
        self._instances_view = instances_view
        self._instances_model = instances_model
        self._instances_proxy = instances_proxy

        self._instances_delegate = instances_delegate
        self._plugins_delegate = plugins_delegate

        self._skipped_plugins_check = skipped_plugins_check
        self._plugins_view = plugins_view
        self._plugins_model = plugins_model
        self._plugins_proxy = plugins_proxy

        self._details_widget = details_widget
        self._details_tab_widget = details_tab_widget
        self._details_tabs = details_tabs
        self._details_stack = details_stack
        self._details_widgets_by_tab = {
            "logs": logs_text_widget,
            "plugins": plugins_details_widget,
            "crashed": plugin_load_report_widget,
        }
        self._details_popup = details_popup

    def _on_instance_view_clicked(self, index):
        if not index.isValid() or not index.data(ITEM_IS_GROUP_ROLE):
            return

        if self._instances_view.isExpanded(index):
            self._instances_view.collapse(index)
        else:
            self._instances_view.expand(index)

    def _on_plugin_view_clicked(self, index):
        if not index.isValid() or not index.data(ITEM_IS_GROUP_ROLE):
            return

        if self._plugins_view.isExpanded(index):
            self._plugins_view.collapse(index)
        else:
            self._plugins_view.expand(index)

    def set_active(self, active):
        for tab, widget in self._details_widgets_by_tab.items():
            is_current = self._details_tabs.is_current_tab(tab)
            widget.set_active(active and is_current)

        if not active:
            self.close_details_popup()

    def set_report_data(self, report_data):
        report = PublishReport.from_data(report_data)
        self.set_report(report)

    def set_report(
        self, report: PublishReport | None, follow_logs: bool = False
    ) -> None:
        """Set report to show.

        Selected instances and plugins, expanded groups and logs filters
            are kept, also when the report is of a new publishing. Plugins
            are matched by their name, their ids change on reset.

        Args:
            report (PublishReport | None): Report to show.
            follow_logs (bool): Show the newest logs, unless the logs were
                scrolled up. Used while publishing.

        """
        old_report = self._report_item
        had_crashed_paths = bool(
            old_report is not None and old_report.blocking_crashed_paths
        )
        instances_scroll = self._instances_view.verticalScrollBar().value()
        plugins_scroll = self._plugins_view.verticalScrollBar().value()

        self._ignore_selection_changes = True

        self._report_item = report
        errored_instance_ids = set()
        errored_plugin_ids = set()
        warned_plugin_ids = set()
        if report is not None:
            logs_summary = report.get_logs_summary()
            errored_instance_ids = logs_summary.errored_instance_ids
            errored_plugin_ids = logs_summary.errored_plugin_ids
            warned_plugin_ids = logs_summary.warned_plugin_ids
        if self._instances_model.set_report(report, errored_instance_ids):
            self._set_view_state(
                self._instances_view,
                ITEM_KEY_ROLE,
                self._selected_instance_keys,
                instances_scroll,
            )
        if self._plugins_model.set_report(
            report, errored_plugin_ids, warned_plugin_ids
        ):
            self._set_view_state(
                self._plugins_view,
                ITEM_KEY_ROLE,
                self._selected_plugin_names,
                plugins_scroll,
            )

        self._ignore_selection_changes = False

        instance_ids = self._get_selected_ids(self._instances_view)
        if report is not None and not report.instances_by_id:
            # Selected instances are not collected yet, show no logs of
            #   other instances meanwhile
            instance_ids = set(self._selected_instance_keys)
        plugin_ids = self._get_selected_ids(self._plugins_view)
        self._logs_text_widget.set_instance_filter(instance_ids)
        self._logs_text_widget.set_plugin_filter(plugin_ids)
        self._logs_text_widget.set_report(report, follow_logs)
        self._plugin_load_report_widget.set_report(report)
        self._plugins_details_widget.set_plugin_filter(plugin_ids)
        self._plugins_details_widget.set_report(report)
        if (
            report is not None
            and report.blocking_crashed_paths
            and not had_crashed_paths
        ):
            self._details_tabs.set_current_tab("crashed")

    def show_error(
        self, plugin_id: str | None, instance_id: str | None
    ) -> None:
        """Select the plugin and the instance of the error.

        Logs are scrolled to the traceback of the error.

        """
        self._details_tabs.set_current_tab("logs")
        for view, item_id in (
            (self._plugins_view, plugin_id),
            (self._instances_view, instance_id),
        ):
            index = self._find_index(view, item_id)
            if index is None:
                view.clearSelection()
                continue
            view.selectionModel().select(
                index,
                QtCore.QItemSelectionModel.ClearAndSelect
                | QtCore.QItemSelectionModel.Rows,
            )
            view.scrollTo(index, QtWidgets.QAbstractItemView.PositionAtCenter)
        self._logs_text_widget.show_traceback()

    @staticmethod
    def _find_index(
        view: QtWidgets.QTreeView, item_id: str | None
    ) -> QtCore.QModelIndex | None:
        if item_id is None:
            return None
        model = view.model()
        for row in range(model.rowCount()):
            group_index = model.index(row, 0)
            if group_index.data(ITEM_ID_ROLE) == item_id:
                return group_index
            for child_row in range(model.rowCount(group_index)):
                index = model.index(child_row, 0, group_index)
                if index.data(ITEM_ID_ROLE) == item_id:
                    return index
        return None

    @staticmethod
    def _get_selected_ids(view: QtWidgets.QTreeView) -> set[str]:
        return {
            index.data(ITEM_ID_ROLE)
            for index in view.selectionModel().selectedRows()
            if index.isValid()
        }

    def _set_view_state(
        self,
        view: QtWidgets.QTreeView,
        key_role: int,
        selected_keys: set,
        scroll_value: int,
    ) -> None:
        model = view.model()
        selection = QtCore.QItemSelection()
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            if index.data(ITEM_IS_GROUP_ROLE):
                view.setExpanded(
                    index,
                    index.data(ITEM_ID_ROLE) not in self._collapsed_group_ids,
                )
                indexes = [
                    model.index(child_row, 0, index)
                    for child_row in range(model.rowCount(index))
                ]
            else:
                indexes = [index]
            for item_index in indexes:
                if item_index.data(key_role) in selected_keys:
                    selection.select(item_index, item_index)

        view.selectionModel().select(
            selection,
            QtCore.QItemSelectionModel.ClearAndSelect
            | QtCore.QItemSelectionModel.Rows,
        )
        view.doItemsLayout()
        view.verticalScrollBar().setValue(scroll_value)

    def _on_tab_change(self, old_tab: str, new_tab: str) -> None:
        new_widget = self._details_widgets_by_tab[new_tab]
        self._details_stack.setCurrentWidget(new_widget)
        self._details_widgets_by_tab[old_tab].set_active(False)
        new_widget.set_active(True)

    def _on_group_expand_change(self, index):
        if self._ignore_selection_changes:
            return
        group_id = index.data(ITEM_ID_ROLE)
        view = self.sender()
        if view.isExpanded(index):
            self._collapsed_group_ids.discard(group_id)
        else:
            self._collapsed_group_ids.add(group_id)

    def _on_instance_change(self, *_args):
        if self._ignore_selection_changes:
            return

        instance_ids = set()
        instance_keys = set()
        for index in self._instances_view.selectionModel().selectedRows():
            instance_ids.add(index.data(ITEM_ID_ROLE))
            instance_keys.add(index.data(ITEM_KEY_ROLE))
        self._selected_instance_keys = instance_keys
        self._logs_text_widget.set_instance_filter(instance_ids)

    def _on_plugin_change(self, *_args):
        if self._ignore_selection_changes:
            return

        plugin_ids = set()
        plugin_names = set()
        for index in self._plugins_view.selectionModel().selectedRows():
            plugin_ids.add(index.data(ITEM_ID_ROLE))
            plugin_names.add(index.data(ITEM_KEY_ROLE))
        self._selected_plugin_names = plugin_names

        self._logs_text_widget.set_plugin_filter(plugin_ids)
        self._plugins_details_widget.set_plugin_filter(plugin_ids)

    def _on_skipped_plugin_check(self):
        self._plugins_proxy.set_ignore_skipped(
            self._skipped_plugins_check.isChecked()
        )

    def _on_removed_instances_check(self):
        self._instances_proxy.set_ignore_removed(
            self._removed_instances_check.isChecked()
        )

    def _on_details_popup(self):
        self._details_widget.setVisible(False)
        self._details_popup_btn.setVisible(False)
        self._details_popup.show()

    def _on_popup_close(self):
        self._details_widget.setVisible(True)
        self._details_popup_btn.setVisible(True)
        layout = self._details_widget.layout()
        layout.insertWidget(0, self._details_tab_widget)

    def close_details_popup(self):
        if self._details_popup.isVisible():
            self._details_popup.close()

    def is_details_popup_visible(self) -> bool:
        return self._details_popup.isVisible()
