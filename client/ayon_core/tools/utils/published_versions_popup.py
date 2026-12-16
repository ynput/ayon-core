from __future__ import annotations

import typing
from datetime import datetime
from typing import Callable, Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.lib import MaterialSymbolsIcon
from ayon_core.ui.components import AYContainer, AYFrame, AYLabel, AYLineEdit
from ayon_core.ui.components.scroll_area import AYScrollBar
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.ui.variants import QPushButtonVariants

from .delegates import pretty_date
from .lib import get_qt_icon

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models import PublishedVersionItem
    from ayon_core.ui.components.user_avatars import UserAvatarCache

# 'PublishedVersionItem' of a version row, None for a folder row
VERSION_ITEM_ROLE = QtCore.Qt.UserRole + 1
THUMBNAIL_PATH_ROLE = QtCore.Qt.UserRole + 2
# Lowercase text the filter is matched against
SEARCH_TEXT_ROLE = QtCore.Qt.UserRole + 3

POPUP_WIDTH = 440
FOLDER_ROW_HEIGHT = 26
VERSION_ROW_HEIGHT = 46
THUMBNAIL_SIZE = QtCore.QSize(64, 36)
AVATAR_SIZE = 16
ICON_SIZE = 14
# Versions shown by the hovered popup, the pinned one shows all of them
MAX_HOVER_VERSIONS = 5
# Part of the screen height the list of the pinned popup can take
MAX_LIST_HEIGHT_RATIO = 0.6
# Space between the icon and the popup
POPUP_GAP = 4
# Space between the icon and the popup the cursor can cross
HOVER_MARGIN = 6


class _VersionsDelegate(QtWidgets.QStyledItemDelegate):
    """Paints folder rows and version rows of the popup."""

    def __init__(
        self,
        avatar_cache: UserAvatarCache,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(parent)
        style_model = get_ayon_style().model
        palette = style_model.base_palette
        self._avatar_cache = avatar_cache
        self._text_color = palette.color(
            QtGui.QPalette.Active, QtGui.QPalette.WindowText
        )
        self._dim_color = palette.color(
            QtGui.QPalette.Active, QtGui.QPalette.PlaceholderText
        )
        self._chip_color = QtGui.QColor(
            style_model.palette()[
                "--md-sys-color-surface-container-highest-dark"
            ]
        )
        self._thumbnail_color = QtGui.QColor(
            style_model.get_style(
                "QPushButton", variant=QPushButtonVariants.Thumbnail.value
            ).get("background-color", "#000000")
        )
        self._thumbnails_by_key: dict[
            tuple[str, float], Optional[QtGui.QPixmap]
        ] = {}

    def sizeHint(self, option, index):
        if index.data(VERSION_ITEM_ROLE) is None:
            return QtCore.QSize(option.rect.width(), FOLDER_ROW_HEIGHT)
        return QtCore.QSize(option.rect.width(), VERSION_ROW_HEIGHT)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        version_item = index.data(VERSION_ITEM_ROLE)
        if version_item is None:
            self._paint_folder(
                painter, option, index.data(QtCore.Qt.DisplayRole)
            )
        else:
            self._paint_version(
                painter,
                option,
                version_item,
                index.data(THUMBNAIL_PATH_ROLE),
            )
        painter.restore()

    @staticmethod
    def _font(option, rel_size: int) -> QtGui.QFont:
        font = QtGui.QFont(option.font)
        font.setPointSizeF(
            QtGui.QFontInfo(option.font).pointSizeF() + rel_size
        )
        return font

    def _paint_folder(self, painter, option, folder_path: str) -> None:
        rect = option.rect.adjusted(0, 8, 0, -2)
        icon_rect = QtCore.QRect(0, 0, 15, 15)
        icon_rect.moveCenter(rect.center())
        icon_rect.moveLeft(rect.left())
        get_qt_icon(
            MaterialSymbolsIcon(name="folder", color=self._dim_color.name())
        ).paint(painter, icon_rect)

        font = self._font(option, -1)
        text_rect = rect.adjusted(icon_rect.width() + 5, 0, 0, 0)
        painter.setFont(font)
        painter.setPen(self._dim_color)
        painter.drawText(
            text_rect,
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            QtGui.QFontMetrics(font).elidedText(
                folder_path, QtCore.Qt.ElideMiddle, text_rect.width()
            ),
        )

    def _paint_version(
        self,
        painter,
        option,
        version_item: PublishedVersionItem,
        thumbnail_path: Optional[str],
    ) -> None:
        rect = option.rect.adjusted(4, 5, -4, -5)
        thumbnail_rect = QtCore.QRect(rect.topLeft(), THUMBNAIL_SIZE)
        self._paint_thumbnail(
            painter,
            thumbnail_rect,
            thumbnail_path,
            version_item.product_icon["name"],
        )

        font = QtGui.QFont(option.font)
        metrics = QtGui.QFontMetrics(font)
        small_font = self._font(option, -1)
        small_metrics = QtGui.QFontMetrics(small_font)

        # Status on the right
        status_width = small_metrics.horizontalAdvance(version_item.status)
        if version_item.status_icon:
            status_width += ICON_SIZE + 4
        status_rect = QtCore.QRect(
            rect.right() - status_width + 1,
            rect.top(),
            status_width,
            rect.height(),
        )
        status_text_rect = QtCore.QRect(status_rect)
        if version_item.status_icon:
            icon_rect = QtCore.QRect(0, 0, ICON_SIZE, ICON_SIZE)
            icon_rect.moveCenter(status_rect.center())
            icon_rect.moveLeft(status_rect.left())
            get_qt_icon(MaterialSymbolsIcon(
                name=version_item.status_icon,
                color=version_item.status_color or self._text_color.name(),
            )).paint(painter, icon_rect)
            status_text_rect.setLeft(icon_rect.right() + 5)
        painter.setFont(small_font)
        painter.setPen(self._text_color)
        painter.drawText(
            status_text_rect,
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            version_item.status,
        )

        text_left = thumbnail_rect.right() + 11
        text_right = status_rect.left() - 10

        # Product icon, name and version
        line_rect = QtCore.QRect(
            text_left, rect.top(), text_right - text_left, 18
        )
        product_icon = version_item.product_icon
        icon_rect = QtCore.QRect(0, 0, ICON_SIZE, ICON_SIZE)
        icon_rect.moveCenter(line_rect.center())
        icon_rect.moveLeft(line_rect.left())
        get_qt_icon(MaterialSymbolsIcon(
            name=product_icon["name"], color=product_icon["color"]
        )).paint(painter, icon_rect)

        chip_font = self._font(option, -2)
        chip_metrics = QtGui.QFontMetrics(chip_font)
        chip_text = f"v{version_item.version:03d}"
        chip_width = chip_metrics.horizontalAdvance(chip_text) + 10
        name_left = icon_rect.right() + 7
        name = metrics.elidedText(
            version_item.product_name,
            QtCore.Qt.ElideRight,
            max(0, line_rect.right() - name_left - chip_width - 6),
        )
        painter.setFont(font)
        painter.drawText(
            QtCore.QRect(
                name_left,
                line_rect.top(),
                line_rect.right() - name_left,
                line_rect.height(),
            ),
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            name,
        )
        chip_rect = QtCore.QRect(
            0, 0, chip_width, chip_metrics.height() + 2
        )
        chip_rect.moveCenter(line_rect.center())
        chip_rect.moveLeft(name_left + metrics.horizontalAdvance(name) + 6)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(self._chip_color)
        painter.drawRoundedRect(chip_rect, 3, 3)
        painter.setFont(chip_font)
        painter.setPen(self._text_color)
        painter.drawText(chip_rect, QtCore.Qt.AlignCenter, chip_text)

        # Avatar, author and date
        line_rect = QtCore.QRect(
            text_left, rect.top() + 20, text_right - text_left, AVATAR_SIZE
        )
        left = line_rect.left()
        author_name = version_item.author_full_name or version_item.author
        if version_item.author:
            pixmap = self._avatar_cache.pixmap(
                version_item.author, author_name, AVATAR_SIZE
            )
            if pixmap is not None:
                painter.drawPixmap(
                    QtCore.QRect(
                        left, line_rect.top(), AVATAR_SIZE, AVATAR_SIZE
                    ),
                    pixmap,
                )
            left += AVATAR_SIZE + 5
        created_at = datetime.fromisoformat(version_item.created_at)
        text = pretty_date(created_at.astimezone().replace(tzinfo=None))
        if author_name:
            # Name is elided before the date
            text = f" · {text}"
            text = small_metrics.elidedText(
                author_name,
                QtCore.Qt.ElideRight,
                max(
                    0,
                    line_rect.right() - left
                    - small_metrics.horizontalAdvance(text),
                ),
            ) + text
        painter.setFont(small_font)
        painter.setPen(self._dim_color)
        painter.drawText(
            QtCore.QRect(
                left,
                line_rect.top(),
                line_rect.right() - left,
                line_rect.height(),
            ),
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            text,
        )

    def _paint_thumbnail(
        self,
        painter,
        rect: QtCore.QRect,
        path: Optional[str],
        placeholder_icon: str,
    ) -> None:
        painter.save()
        clip_path = QtGui.QPainterPath()
        clip_path.addRoundedRect(QtCore.QRectF(rect), 4, 4)
        painter.setClipPath(clip_path)
        painter.fillRect(rect, self._thumbnail_color)
        pixmap = None
        if path:
            pixmap = self._get_thumbnail_pixmap(
                path, painter.device().devicePixelRatioF()
            )
        if pixmap is not None:
            painter.drawPixmap(rect, pixmap)
        else:
            icon_rect = QtCore.QRect(0, 0, 18, 18)
            icon_rect.moveCenter(rect.center())
            get_qt_icon(MaterialSymbolsIcon(
                name=placeholder_icon, color="#10ffffff"
            )).paint(painter, icon_rect)
        painter.restore()

    def _get_thumbnail_pixmap(
        self, path: str, pixel_ratio: float
    ) -> Optional[QtGui.QPixmap]:
        key = (path, pixel_ratio)
        if key in self._thumbnails_by_key:
            return self._thumbnails_by_key[key]
        pixmap = QtGui.QPixmap(path)
        if pixmap.isNull():
            self._thumbnails_by_key[key] = None
            return None
        # Cover the whole thumbnail area, crop what overflows
        size = THUMBNAIL_SIZE * pixel_ratio
        pixmap = pixmap.scaled(
            size,
            QtCore.Qt.KeepAspectRatioByExpanding,
            QtCore.Qt.SmoothTransformation,
        )
        pixmap = pixmap.copy(
            (pixmap.width() - size.width()) // 2,
            (pixmap.height() - size.height()) // 2,
            size.width(),
            size.height(),
        )
        pixmap.setDevicePixelRatio(pixel_ratio)
        self._thumbnails_by_key[key] = pixmap
        return pixmap


class _VersionsView(QtWidgets.QListView):
    """List of versions with the background of the popup."""

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self._bg_color = QtGui.QColor(
            get_ayon_style().model.get_style(
                "QFrame", variant=AYFrame.Variants.Popover.value
            ).get("background-color", "#000000")
        )

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        # Paint over background of the application stylesheet
        painter = QtGui.QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), self._bg_color)
        painter.end()
        super().paintEvent(event)


class PublishedVersionsPopup(AYFrame):
    """Versions published from a workfile, shown next to its icon.

    The popup is right of the icon, or left of it when there is no space
    on the screen, so it does not cover icons of other workfiles.

    Hovering the icon shows the popup with the first versions until the
    cursor leaves the icon and the popup. Clicking the icon pins it: it
    stays open until a click outside of it and has a filter of all the
    versions.

    Thumbnails of visible versions are fetched in the background.

    Args:
        avatar_cache (UserAvatarCache): Avatars of the authors.
        get_thumbnail_paths (Callable[[set[str]], dict[str, str | None]]):
            Paths to thumbnails by version id. Called outside of the main
            thread.
        parent (QtWidgets.QAbstractScrollArea): View with the workfiles.

    """

    def __init__(
        self,
        avatar_cache: UserAvatarCache,
        get_thumbnail_paths: Callable[[set[str]], dict[str, Optional[str]]],
        parent: QtWidgets.QAbstractScrollArea,
    ) -> None:
        super().__init__(parent, variant=AYFrame.Variants.Popover)
        self.setFixedWidth(POPUP_WIDTH)

        header = AYContainer(
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Popover,
            layout_spacing=6,
        )
        header.add_widget(AYLabel(
            icon="chip_extraction",
            icon_color=get_ayon_style().model.palette()[
                "--md-sys-color-primary-dark"
            ],
            icon_size=18,
        ))
        header.add_widget(
            AYLabel("Published from this workfile", bold=True), stretch=1
        )
        count_label = AYLabel(dim=True, rel_text_size=-1)
        header.add_widget(count_label)

        filter_input = AYLineEdit(
            placeholder="Filter by product, folder, status or author...",
            variant=AYLineEdit.Variants.Search_Field,
        )

        model = QtGui.QStandardItemModel(self)
        view = _VersionsView(self)
        view.setModel(model)
        view.setItemDelegate(_VersionsDelegate(avatar_cache, view))
        view.setFrameShape(QtWidgets.QFrame.NoFrame)
        view.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        view.setFocusPolicy(QtCore.Qt.NoFocus)
        view.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollPerPixel
        )
        view.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        view.setVerticalScrollBar(AYScrollBar(QtCore.Qt.Vertical))

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(6)
        more_label = AYLabel(dim=True, rel_text_size=-1)

        layout.addWidget(header)
        layout.addWidget(filter_input)
        layout.addWidget(view)
        layout.addWidget(more_label)

        hide_timer = QtCore.QTimer(self)
        hide_timer.setInterval(100)
        # Wait for scrolling to stop before thumbnails are fetched
        thumbnails_timer = QtCore.QTimer(self)
        thumbnails_timer.setSingleShot(True)
        thumbnails_timer.setInterval(50)

        hide_timer.timeout.connect(self._on_hide_timer)
        thumbnails_timer.timeout.connect(self._fetch_visible_thumbnails)
        view.verticalScrollBar().valueChanged.connect(
            lambda: thumbnails_timer.start()
        )
        filter_input.textChanged.connect(self._on_filter_change)
        avatar_cache.avatar_updated.connect(view.viewport().update)
        # Hovered icon moves away with the content
        parent.verticalScrollBar().valueChanged.connect(self.hide)

        self._get_thumbnail_paths = get_thumbnail_paths
        self._header = header
        self._count_label = count_label
        self._more_label = more_label
        self._filter_input = filter_input
        self._model = model
        self._view = view
        self._hide_timer = hide_timer
        self._thumbnails_timer = thumbnails_timer
        self._anchor_rect = QtCore.QRect()
        self._pinned = True
        self._version_items: list[PublishedVersionItem] = []
        self._items_by_id: dict[str, QtGui.QStandardItem] = {}
        self._requested_thumbnail_ids: set[str] = set()
        self._context_id = f"published_versions_popup_{id(self)}"

        self._set_pinned(False)

    def show_versions(
        self,
        version_items: list[PublishedVersionItem],
        anchor_rect: QtCore.QRect,
        pinned: bool = False,
    ) -> None:
        """Show versions next to the icon.

        Args:
            version_items (list[PublishedVersionItem]): Versions sorted by
                folder path.
            anchor_rect (QtCore.QRect): Geometry of the icon in the
                viewport of the view, with icons right of it that should
                not be covered.
            pinned (bool): Keep the popup open until a click outside of
                it, with a filter of the versions.

        """
        viewport = self.parentWidget().viewport()
        self._anchor_rect = QtCore.QRect(
            viewport.mapToGlobal(anchor_rect.topLeft()), anchor_rect.size()
        )
        if version_items != self._version_items:
            self._set_version_items(version_items)
        self._set_pinned(pinned)
        QtWidgets.QToolTip.hideText()
        self._move_to_anchor()
        self._view.scrollToTop()
        self.show()
        if pinned:
            self._filter_input.setFocus()
        else:
            self._hide_timer.start()
        self._thumbnails_timer.start()

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        self.setAttribute(QtCore.Qt.WA_NoMouseReplay, False)

    def hideEvent(self, event: QtGui.QHideEvent) -> None:
        super().hideEvent(event)
        self._hide_timer.stop()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        # Click on the icon closes the pinned popup, the click must not
        #   get to the view where it would pin the popup again
        if (
            not self.rect().contains(event.pos())
            and self._anchor_rect.contains(self.mapToGlobal(event.pos()))
        ):
            self.setAttribute(QtCore.Qt.WA_NoMouseReplay, True)
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def _set_pinned(self, pinned: bool) -> None:
        self._filter_input.clear()
        self._filter_input.setVisible(pinned)
        if pinned == self._pinned:
            return
        self._pinned = pinned
        # 'Popup' is closed by Qt on a click outside and gets key input
        window_type = QtCore.Qt.Popup if pinned else QtCore.Qt.ToolTip
        self.setWindowFlags(
            window_type
            | QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.NoDropShadowWindowHint
        )
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, not pinned)

    def _set_version_items(
        self, version_items: list[PublishedVersionItem]
    ) -> None:
        get_task_queue().clear_context_tasks(self._context_id)
        self._version_items = version_items
        self._items_by_id = {}
        self._requested_thumbnail_ids = set()
        self._model.clear()

        items = []
        folder_path = None
        for version_item in version_items:
            if version_item.folder_path != folder_path:
                folder_path = version_item.folder_path
                folder_item = QtGui.QStandardItem(folder_path)
                folder_item.setFlags(QtCore.Qt.ItemIsEnabled)
                items.append(folder_item)
            item = QtGui.QStandardItem()
            item.setFlags(QtCore.Qt.ItemIsEnabled)
            item.setData(version_item, VERSION_ITEM_ROLE)
            item.setData(
                " ".join(filter(None, (
                    version_item.product_name,
                    f"v{version_item.version:03d}",
                    version_item.folder_path,
                    version_item.status,
                    version_item.author,
                    version_item.author_full_name,
                ))).lower(),
                SEARCH_TEXT_ROLE,
            )
            self._items_by_id[version_item.version_id] = item
            items.append(item)
        self._model.invisibleRootItem().appendRows(items)
        self._update_count_label(len(version_items))

    def _get_list_height(self, max_versions: Optional[int] = None) -> int:
        height = 0
        versions_count = 0
        for row in range(self._model.rowCount()):
            if versions_count == max_versions:
                break
            if self._view.isRowHidden(row):
                continue
            if self._model.item(row).data(VERSION_ITEM_ROLE) is None:
                height += FOLDER_ROW_HEIGHT
            else:
                height += VERSION_ROW_HEIGHT
                versions_count += 1
        return height

    def _update_count_label(self, visible_count: int) -> None:
        total_count = len(self._version_items)
        text = f"{total_count} version{'s' if total_count != 1 else ''}"
        if self._filter_input.text().strip():
            text = f"{visible_count} of {text}"
        self._count_label.setText(text)

    def _on_filter_change(self, text: str) -> None:
        words = text.lower().split()
        visible_count = 0
        folder_row = None
        folder_visible = False
        for row in range(self._model.rowCount()):
            search_text = self._model.item(row).data(SEARCH_TEXT_ROLE)
            if search_text is None:
                if folder_row is not None:
                    self._view.setRowHidden(folder_row, not folder_visible)
                folder_row = row
                folder_visible = False
                continue
            visible = all(word in search_text for word in words)
            self._view.setRowHidden(row, not visible)
            if visible:
                folder_visible = True
                visible_count += 1
        if folder_row is not None:
            self._view.setRowHidden(folder_row, not folder_visible)
        self._update_count_label(visible_count)
        self._update_size()
        self._thumbnails_timer.start()

    def _fetch_visible_thumbnails(self) -> None:
        if not self.isVisible():
            return
        viewport_rect = self._view.viewport().rect()
        version_ids = set()
        for row in range(self._model.rowCount()):
            index = self._model.index(row, 0)
            version_item = index.data(VERSION_ITEM_ROLE)
            if (
                version_item is None
                or version_item.version_id in self._requested_thumbnail_ids
                or self._view.isRowHidden(row)
                or not self._view.visualRect(index).intersects(viewport_rect)
            ):
                continue
            version_ids.add(version_item.version_id)
        if not version_ids:
            return
        self._requested_thumbnail_ids |= version_ids
        get_task_queue().enqueue(AsyncTask(
            name="fetch_published_versions_thumbnails",
            function=lambda: self._get_thumbnail_paths(version_ids),
            callback=lambda result: self._on_thumbnails_fetched(
                version_ids, result
            ),
            context_id=self._context_id,
            cancellable=True,
        ))

    def _on_thumbnails_fetched(
        self,
        version_ids: set[str],
        result: Optional[dict[str, Optional[str]]],
    ) -> None:
        # Fetching failed, thumbnails are fetched again when shown
        if result is None:
            self._requested_thumbnail_ids -= version_ids
            return
        for version_id, path in result.items():
            item = self._items_by_id.get(version_id)
            # Versions changed meanwhile
            if item is not None and path:
                item.setData(path, THUMBNAIL_PATH_ROLE)

    def _get_screen_rect(self) -> QtCore.QRect:
        screen = (
            QtWidgets.QApplication.screenAt(self._anchor_rect.center())
            or self.screen()
        )
        return screen.availableGeometry()

    def _update_size(self) -> None:
        versions_count = len(self._version_items)
        if self._pinned:
            list_height = min(
                self._get_list_height(),
                int(self._get_screen_rect().height() * MAX_LIST_HEIGHT_RATIO),
            )
        else:
            list_height = self._get_list_height(MAX_HOVER_VERSIONS)
        self._view.setFixedHeight(list_height)
        more_versions = (
            not self._pinned and versions_count > MAX_HOVER_VERSIONS
        )
        self._more_label.setVisible(more_versions)
        if more_versions:
            self._more_label.setText(
                f"Click the icon to search all {versions_count} versions"
            )
        self.adjustSize()
        self.layout().activate()

    def _move_to_anchor(self) -> None:
        anchor = self._anchor_rect
        screen_rect = self._get_screen_rect()
        self._update_size()

        # Header is next to the icon
        pos = QtCore.QPoint(
            anchor.right() + 1 + POPUP_GAP,
            anchor.center().y() - self._header.geometry().center().y(),
        )
        # Left of the icon when there is no space on the right
        if pos.x() + self.width() > screen_rect.right() + 1:
            pos.setX(max(
                screen_rect.left(), anchor.left() - POPUP_GAP - self.width()
            ))
        # Popup is next to the icon, moving it up does not cover the icon
        pos.setY(max(
            screen_rect.top(),
            min(pos.y(), screen_rect.bottom() + 1 - self.height()),
        ))
        self.move(pos)

    def _on_hide_timer(self) -> None:
        if self._pinned:
            return
        anchor = self._anchor_rect
        geometry = self.geometry()
        # Space between the icon and the popup
        gap_rect = QtCore.QRect(anchor)
        gap_rect.setLeft(min(anchor.left(), geometry.left()))
        gap_rect.setRight(max(anchor.right(), geometry.right()))
        hover_region = QtGui.QRegion()
        for rect in (anchor, geometry, gap_rect):
            hover_region = hover_region.united(QtGui.QRegion(rect.adjusted(
                -HOVER_MARGIN, -HOVER_MARGIN, HOVER_MARGIN, HOVER_MARGIN
            )))
        view = self.parentWidget()
        if (
            not hover_region.contains(QtGui.QCursor.pos())
            or not view.isVisible()
            or not view.window().isActiveWindow()
        ):
            self.hide()
