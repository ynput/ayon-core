from __future__ import annotations

from functools import partial
from pathlib import Path

from qtpy import QtWidgets, QtCore, QtGui, shiboken

from ayon_core import resources
from ayon_core.lib import Logger, get_ayon_username
from ayon_core.lib.events import register_event_callback
from ayon_core.tools.utils import ConnectionOverlay
from ayon_core.tools.browser.ui._browser_cell_delegates import (
    BooleanCheckboxDelegate,
    EntityLinkDelegate,
    PrettyTimeDelegate,
    StatusDelegate,
    TagsDelegate,
    UserDelegate,
)
from ayon_core.tools.browser.ui._browser_thumbnails import (
    _thumbnail_loader,
)
from ayon_core.tools.browser.ui._browser_toolbar import (
    AddColumnButton,
    GroupByMenu,
)
from ayon_core.tools.browser.ui.browser_group_by import get_attribute_icon
from ayon_core.ui.components import AYMenu
from ayon_core.ui.components.buttons import AYButton, AYButtonMenu
from ayon_core.ui.components.container import AYContainer
from ayon_core.ui.components.empty_placeholder import AYEmptyPlaceholder
from ayon_core.ui.components.page_button import AYPageButton
from ayon_core.ui.components.slider import AYSlider
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.components.user_avatars import UserAvatarCache
from ayon_core.ui.components.table_filter import (
    AYTableFilter,
    FilterCriterion,
)
from ayon_core.ui.components.table_model import (
    FilterEntry,
    TableColumn,
    ValueOption,
)
from ayon_core.ui.components.views import (
    AYViewSelector,
    ColumnState,
    GroupingDef,
    ServerViewManager,
    View,
    ViewBindings,
    ViewSettings,
)
from ayon_core.ui.style import get_ayon_style
from ayon_core.ui.utils import QSignalBlocker

from .control import SceneInventoryController
from .model import InventoryModel
from .rows import (
    GROUP_BY_NONE,
    GROUP_BY_OPTIONS,
    GROUP_BY_REPRESENTATION,
    get_container_rows,
    get_outdated_item_ids,
    get_updatable_rows,
    group_rows,
)
from .view import SceneInventoryView

log = Logger.get_logger(__name__)

INVENTORY_CSS_PATH = Path(__file__).parent / "sceneinventory_style.css"
VIEW_TYPE = "desktop.sceneinventory"
DEFAULT_ROW_HEIGHT = 24
DEFAULT_SORT_KEY = "label"
DEFAULT_VISIBLE_COLUMNS = {
    "thumbnail",
    "label",
    "productName",
    "version",
    "status",
    "count",
    "productType",
    "author",
    "createdAt",
    "folderPath",
    "representation",
    "comment",
    "activeSite",
    "remoteSite",
}
# Events after which the scene may have other containers. 'new' and 'open'
#   are emitted by hosts, 'containers.changed' by 'LoadContext'.
SCENE_CHANGE_TOPICS = (
    "new", "open", "workfile.opened", "containers.changed"
)
# Shown only when grouping
GROUP_COLUMNS = {"count"}
OUTDATED_FILTER_KEY = "outdated"
# Toolbar buttons drop their text to keep the filter bar this wide
MIN_FILTER_BAR_WIDTH = 200


class ThumbnailDelegate(QtWidgets.QStyledItemDelegate):
    """Paint the version thumbnail of a row.

    Loaded thumbnails are kept in memory, so rows are repainted with
    their thumbnails right away when they are refreshed. A thumbnail is
    fetched the first time it is painted.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self._pixmap_by_key = {}

    def paint_content(self, painter, option, index, content_rect, styles):
        row = index.data(QtCore.Qt.UserRole) or {}
        ids = (
            row.get("project_name"),
            row.get("_version_id"),
            row.get("_thumbnail_id"),
        )
        if not all(ids):
            return
        key = "/".join(ids)
        if key not in self._pixmap_by_key:
            self._pixmap_by_key[key] = None
            get_task_queue().enqueue(AsyncTask(
                name=f"sceneinventory_thumbnail_{key}",
                function=partial(_thumbnail_loader, key),
                callback=partial(self._on_thumbnail_loaded, key),
                priority=2,
            ))
        pixmap = self._pixmap_by_key[key]
        if pixmap is None:
            return
        size = pixmap.size().scaled(
            content_rect.adjusted(0, 1, 0, -1).size(),
            QtCore.Qt.KeepAspectRatio,
        )
        rect = QtCore.QRect(QtCore.QPoint(0, 0), size)
        rect.moveCenter(content_rect.center())
        painter.save()
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.drawPixmap(rect, pixmap)
        painter.restore()

    def _on_thumbnail_loaded(self, key, path):
        if not shiboken.isValid(self) or not path:
            return
        pixmap = QtGui.QPixmap(path)
        if pixmap.isNull():
            return
        # Large enough for the highest rows on high DPI screens
        self._pixmap_by_key[key] = pixmap.scaledToHeight(
            min(pixmap.height(), 128), QtCore.Qt.SmoothTransformation
        )
        self.parent().viewport().update()


class CollapsibleButton(AYButton):
    """Button with an icon and a text that can be hidden to save space."""

    def __init__(self, label: str, **kwargs):
        self._label = label
        super().__init__(label, fixed_width=False, **kwargs)

    def set_label(self, label: str) -> None:
        self._label = label
        if self.text():
            self.setText(label)

    def set_label_visible(self, visible: bool) -> None:
        self.setText(self._label if visible else "")

    def get_label_width(self) -> int:
        """Width the button gains by showing its text."""
        return self._get_width(self._label) - self._get_width("")

    def _get_width(self, text: str) -> int:
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        option.text = text
        return get_ayon_style().sizeFromContents(
            QtWidgets.QStyle.CT_PushButton, option, QtCore.QSize(), self
        ).width()


class CustomizeButton(AYButtonMenu):
    """Customize menu with the columns and the row height."""

    columns_requested = QtCore.Signal()
    row_height_changed = QtCore.Signal(int)
    row_height_committed = QtCore.Signal(int)

    def __init__(self, parent=None):
        self._row_height = DEFAULT_ROW_HEIGHT
        self._container = None
        self._row_height_slider = None
        super().__init__(
            "Customize",
            populate_callback=self._populate,
            parent=parent,
            icon="settings",
            variant=AYButton.Variants.Surface,
        )

    def set_row_height(self, height: int) -> None:
        self._row_height = height
        if self._row_height_slider is not None:
            with QSignalBlocker(self._row_height_slider):
                self._row_height_slider.setValue(height)

    def _populate(self, container) -> None:
        self._container = container
        container.setMinimumWidth(260)
        layout = container.layout()
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(16)

        columns_btn = AYPageButton(
            label="Columns", icon="view_column", value=""
        )
        row_height_slider = AYSlider(
            label="Row height",
            variant=AYSlider.Variants.Low,
            value=self._row_height,
            minimum=20,
            maximum=60,
            step=2,
        )
        layout.addWidget(columns_btn, stretch=1)
        layout.addWidget(row_height_slider, stretch=1)

        columns_btn.clicked.connect(self._on_columns_clicked)
        row_height_slider.value_changed.connect(self.row_height_changed)
        row_height_slider.value_committed.connect(self.row_height_committed)

        self._row_height_slider = row_height_slider

    def _on_columns_clicked(self) -> None:
        self._container.close()
        self.columns_requested.emit()


class SceneInventoryWindow(AYContainer):
    """Scene Inventory window"""

    def __init__(self, controller=None, parent=None):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.High,
            layout_margin=8,
            layout_spacing=4,
        )
        if controller is None:
            controller = SceneInventoryController()

        title = "AYON Scene Inventory"
        subtitle = controller.get_window_subtitle()
        if subtitle:
            title += f" - {subtitle}"

        self.setWindowTitle(title)
        self.setWindowIcon(QtGui.QIcon(resources.get_ayon_icon_filepath()))
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.Window)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, False)
        self.setObjectName("SceneInventory")
        self.resize(1300, 560)

        view = SceneInventoryView(controller, self)
        view.set_row_height(DEFAULT_ROW_HEIGHT)
        view.header().setSectionsMovable(True)
        avatar_cache = UserAvatarCache(self)
        delegates = {
            "thumbnail": ThumbnailDelegate(view),
            "status": StatusDelegate(view),
            "boolean": BooleanCheckboxDelegate(view),
            "tags": TagsDelegate(view),
            "author": UserDelegate(avatar_cache, parent=view),
            "createdAt": PrettyTimeDelegate(view),
            "folderPath": EntityLinkDelegate(
                "folder", "_folder_id", parent=view
            ),
            "productName": EntityLinkDelegate(
                "product", "_product_id", parent=view
            ),
        }

        columns = self._create_columns(controller, delegates)
        model = InventoryModel(columns, self)
        model.set_tree_mode(True)

        filter_bar = AYTableFilter(
            model=model,
            parent=self,
            filters=self._create_filters(controller),
            placeholder="Search and filter",
        )
        view.set_inventory_model(model, filter_bar.filter_model)

        add_column_btn = AddColumnButton(view.header())
        add_column_btn.set_columns(model.columns)

        outdated_btn = CollapsibleButton(
            "Outdated",
            icon="history",
            variant=AYButton.Variants.Surface,
            checkable=True,
            tooltip="Show outdated only",
        )
        update_all_btn = CollapsibleButton(
            "Update all",
            icon="upgrade",
            variant=AYButton.Variants.Surface,
            tooltip="Update all outdated to latest version",
        )
        update_all_btn.setEnabled(False)
        refresh_btn = AYButton(
            icon="sync",
            variant=AYButton.Variants.Surface,
            tooltip="Refresh",
        )
        group_by_menu = GroupByMenu(
            parent=self,
            options=GROUP_BY_OPTIONS,
            default_key=GROUP_BY_REPRESENTATION,
        )
        customize_btn = CustomizeButton(self)

        view_bindings = ViewBindings(
            model=model,
            table_view=view,
            filter_bar=filter_bar,
            default_settings=self._get_default_view_settings,
            on_error=self._on_view_binding_error,
        )
        view_manager = ServerViewManager(
            project_name=controller.get_current_project_name() or "",
            parent=self,
        )

        toolbar = AYContainer(
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.High,
            layout_margin=0,
            layout_spacing=4,
        )
        empty_placeholder = AYEmptyPlaceholder(parent=self)
        empty_placeholder.setAttribute(
            QtCore.Qt.WA_TransparentForMouseEvents
        )
        empty_placeholder.setFocusPolicy(QtCore.Qt.NoFocus)
        empty_placeholder.setVisible(False)

        views_widget = QtWidgets.QWidget(self)
        views_layout = QtWidgets.QGridLayout(views_widget)
        views_layout.setContentsMargins(0, 0, 0, 0)
        views_layout.addWidget(view, 0, 0)
        views_layout.addWidget(empty_placeholder, 0, 0)

        self.add_widget(toolbar, stretch=0)
        self.add_widget(views_widget, stretch=1)

        connection_overlay = ConnectionOverlay(controller, self)

        show_timer = QtCore.QTimer()
        show_timer.setInterval(0)
        show_timer.setSingleShot(False)

        show_timer.timeout.connect(self._on_show_timer)
        avatar_cache.avatar_updated.connect(
            lambda _name: view.viewport().update()
        )
        view.data_changed.connect(self._on_refresh_request)
        view.column_state_changed.connect(self._on_column_state_changed)
        view.header().installEventFilter(self)
        view.header().setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        view.header().customContextMenuRequested.connect(
            self._on_header_context_menu
        )
        header = view.header()
        header.geometriesChanged.connect(self._position_add_column_button)
        header.sectionMoved.connect(self._position_add_column_button)
        header.sectionResized.connect(self._position_add_column_button)
        view.horizontalScrollBar().valueChanged.connect(
            self._position_add_column_button
        )
        add_column_btn.column_state_changed.connect(
            self._on_custom_column_state_changed
        )
        filter_bar.filters_changed.connect(self._on_filters_changed)
        filter_model = filter_bar.filter_model
        for signal in (
            filter_model.modelReset,
            filter_model.layoutChanged,
            filter_model.rowsInserted,
            filter_model.rowsRemoved,
        ):
            signal.connect(self._update_empty_state)
        outdated_btn.toggled.connect(self._on_outdated_toggled)
        update_all_btn.clicked.connect(self._on_update_all)
        refresh_btn.clicked.connect(self._on_refresh_clicked)
        group_by_menu.group_by_changed.connect(self._set_group_by)
        customize_btn.columns_requested.connect(self._show_columns_menu)
        customize_btn.row_height_changed.connect(view.set_row_height)
        controller.register_event_callback(
            "ayon.connection.opened",
            self._on_server_connection_opened,
        )
        # The scene is not ready yet when the events are emitted
        check_timer = QtCore.QTimer(self)
        check_timer.setInterval(0)
        check_timer.setSingleShot(True)
        check_timer.timeout.connect(self._check_scene_changes)
        for topic in SCENE_CHANGE_TOPICS:
            register_event_callback(topic, self._on_scene_event)

        self._check_timer = check_timer
        self._show_timer = show_timer
        self._show_counter = 0
        self._controller = controller
        self._view = view
        self._model = model
        self._filter_bar = filter_bar
        self._add_column_btn = add_column_btn
        self._outdated_btn = outdated_btn
        self._update_all_btn = update_all_btn
        self._refresh_btn = refresh_btn
        self._empty_placeholder = empty_placeholder
        self._group_by_menu = group_by_menu
        self._customize_btn = customize_btn
        self._view_bindings = view_bindings
        self._delegates = delegates
        self._avatar_cache = avatar_cache
        self._connection_overlay = connection_overlay
        self._group_by = GROUP_BY_REPRESENTATION
        self._container_rows = []
        # Refresh was postponed because server was not available
        self._refresh_on_connection = False
        self._first_show = True
        self._refreshed = False

        self._apply_default_view()

        view_selector = AYViewSelector(
            bindings=view_bindings,
            manager=view_manager,
            view_type=VIEW_TYPE,
            current_user=self._get_current_user(),
            user_access_level=50,
            allow_studio_scope=False,
            parent=self,
        )
        view_selector.view_applied.connect(self._on_view_applied)
        view_selector.view_deleted.connect(
            lambda _: filter_bar.set_active_criteria([])
        )
        for signal in (
            group_by_menu.group_by_changed,
            customize_btn.row_height_committed,
        ):
            signal.connect(view_selector.notify_view_modified)

        toolbar.add_widget(view_selector, stretch=0)
        toolbar.add_widget(filter_bar, stretch=1)
        toolbar.add_widget(outdated_btn, stretch=0)
        toolbar.add_widget(update_all_btn, stretch=0)
        toolbar.add_widget(refresh_btn, stretch=0)
        toolbar.add_widget(group_by_menu, stretch=0)
        toolbar.add_widget(customize_btn, stretch=0)

        filter_bar.installEventFilter(self)

        self._view_selector = view_selector
        # The selector applied the working view while it was created
        self._sync_applied_view()

    def showEvent(self, event):
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            self.setStyleSheet(INVENTORY_CSS_PATH.read_text())

        self._show_counter = 0
        self._show_timer.start()

    def event(self, event):
        # Hosts don't tell about each change, e.g. deleted nodes or another
        #   active comp, so also check when the user turns to the window.
        if event.type() in (
            QtCore.QEvent.Enter, QtCore.QEvent.WindowActivate
        ):
            self._check_timer.start()
        return super().event(event)

    def keyPressEvent(self, event):
        """Custom keyPressEvent.

        Override keyPressEvent to do nothing so that Maya's panels won't
        take focus when pressing "SHIFT" whilst mouse is over viewport or
        outliner. This way users don't accidentally perform Maya commands
        whilst trying to name an instance.

        """
        pass

    def eventFilter(self, obj, event):
        if obj is self._view.header():
            if event.type() == QtCore.QEvent.Enter:
                self._add_column_btn.set_revealed(True)
            elif event.type() == QtCore.QEvent.Leave:
                self._add_column_btn.set_revealed(False)
        elif obj is self._filter_bar:
            if event.type() == QtCore.QEvent.Resize:
                self._update_button_labels()
        return False

    def refresh(self, force=False):
        self._controller.reset(force)
        self._container_rows = get_container_rows(self._controller)
        self._refreshed = True
        self._update_all_btn.setEnabled(
            bool(get_outdated_item_ids(self._container_rows))
        )
        outdated_count = sum(
            row["outdated"] == "Yes"
            for row in get_updatable_rows(self._container_rows)
        )
        self._outdated_btn.set_label(f"Outdated ({outdated_count})")
        self._update_button_labels()
        self._update_rows()
        self._set_refresh_needed(False)

    def _on_scene_event(self) -> None:
        self._check_timer.start()

    def _check_scene_changes(self) -> None:
        """Highlight the refresh button when the scene has changed."""
        if self._refreshed and self.isVisible():
            self._set_refresh_needed(
                self._controller.have_containers_changed()
            )

    def _set_refresh_needed(self, needed: bool) -> None:
        variants = AYButton.Variants
        self._refresh_btn.set_variant(
            variants.Filled if needed else variants.Surface
        )
        self._refresh_btn.setToolTip(
            "Refresh, the loaded content in the scene has changed"
            if needed else "Refresh"
        )

    def _on_refresh_request(self):
        self.refresh()

    def _on_refresh_clicked(self):
        self.refresh(force=True)

    def _on_show_timer(self):
        if self._show_counter < 3:
            self._show_counter += 1
            return
        self._show_timer.stop()
        # Postpone refresh until server is available
        if self._controller.check_server_available():
            self.refresh()
        else:
            self._refresh_on_connection = True

    def _on_server_connection_opened(self):
        if self._refresh_on_connection:
            self._refresh_on_connection = False
            self.refresh()

    def _on_update_all(self):
        self._view.update_all()

    def _update_button_labels(self) -> None:
        """Show the button texts when they leave room for the filter bar."""
        buttons = (self._outdated_btn, self._update_all_btn)
        filter_width = self._filter_bar.width()
        if not self._outdated_btn.text():
            filter_width -= sum(
                button.get_label_width() for button in buttons
            )
        for button in buttons:
            button.set_label_visible(filter_width >= MIN_FILTER_BAR_WIDTH)

    # --- Grouping ---
    def _set_group_by(self, group_by: str) -> None:
        self._group_by = group_by
        self._view_bindings._last_grouping.group_by = group_by
        self._update_rows()

    def _update_rows(self) -> None:
        rows_by_parent_id = group_rows(self._container_rows, self._group_by)
        has_parents = (
            self._group_by != GROUP_BY_NONE or len(rows_by_parent_id) > 1
        )
        self._model.set_tree_mode(has_parents, False)
        self._view.set_auto_hidden_columns(
            set() if has_parents else GROUP_COLUMNS
        )
        self._model.set_rows(rows_by_parent_id)

    # --- Filters ---
    def _on_filters_changed(self, criteria: list[FilterCriterion]) -> None:
        outdated_only = any(
            criterion.key == OUTDATED_FILTER_KEY
            and criterion.values == ["Yes"]
            and not criterion.exclude
            for criterion in criteria
        )
        with QSignalBlocker(self._outdated_btn):
            self._outdated_btn.setChecked(outdated_only)

    def _on_outdated_toggled(self, checked: bool) -> None:
        criteria = [
            criterion
            for criterion in self._filter_bar.get_criteria()
            if criterion.key != OUTDATED_FILTER_KEY
        ]
        if checked:
            criteria.append(
                FilterCriterion(OUTDATED_FILTER_KEY, "Outdated", ["Yes"])
            )
        self._filter_bar.set_active_criteria(criteria)

    def _update_empty_state(self, *_args) -> None:
        show_empty = (
            self._refreshed
            and not self._filter_bar.filter_model.rowCount()
        )
        self._empty_placeholder.setVisible(show_empty)
        if not show_empty:
            return
        if not self._container_rows:
            text = "No products are loaded in this scene"
        elif self._outdated_btn.isChecked() and all(
            criterion.key == OUTDATED_FILTER_KEY
            for criterion in self._filter_bar.get_criteria()
        ):
            text = "All loaded products are up to date"
        else:
            text = "No loaded products match the active filters"
        self._empty_placeholder.set_text(text)
        self._empty_placeholder.raise_()

    # --- Columns ---
    def _on_header_context_menu(self, position: QtCore.QPoint) -> None:
        header = self._view.header()
        logical = header.logicalIndexAt(position)
        if logical < 0:
            return
        menu = AYMenu(self._view)
        hide_action = menu.addAction("Hide column")
        hide_action.setEnabled(
            sum(
                not header.isSectionHidden(index)
                for index in range(header.count())
            ) > 1
        )
        if menu.exec_(header.mapToGlobal(position)) == hide_action:
            header.setSectionHidden(logical, True)
            self._on_column_state_changed()

    def _on_custom_column_state_changed(self, states: list) -> None:
        if states and not any(state["visible"] for state in states):
            states[0]["visible"] = True
        current_by_name = {
            state.name: state for state in self._view.get_column_state()
        }
        new_states = []
        for state in states:
            current = current_by_name.get(state["name"])
            new_states.append(ColumnState(
                name=state["name"],
                visible=state["visible"],
                pinned=current.pinned if current else False,
                width=current.width if current else None,
            ))
        self._view.set_column_state(new_states)

    def _show_columns_menu(self) -> None:
        self._add_column_btn.show_menu(self._customize_btn)

    def _on_column_state_changed(self) -> None:
        self._add_column_btn.set_column_state(self._view.get_column_state())
        self._position_add_column_button()

    def _position_add_column_button(self, *_args) -> None:
        header = self._view.header()
        visible_right = 0
        for logical in range(header.count()):
            if header.isSectionHidden(logical):
                continue
            visible_right = max(
                visible_right,
                header.sectionViewportPosition(logical)
                + header.sectionSize(logical),
            )
        x_pos = min(
            visible_right + 2,
            max(0, header.width() - self._add_column_btn.width()),
        )
        y_pos = max(
            0, (header.height() - self._add_column_btn.height()) // 2
        )
        self._add_column_btn.move(x_pos, y_pos)

    # --- Views ---
    def _get_default_view_settings(self) -> ViewSettings:
        return ViewSettings(
            columns=[
                ColumnState(
                    name=column.key,
                    visible=column.key in DEFAULT_VISIBLE_COLUMNS,
                )
                for column in self._model.columns
            ],
            sort_by=DEFAULT_SORT_KEY,
            sort_desc=False,
            row_height=DEFAULT_ROW_HEIGHT,
            grouping=GroupingDef(group_by=GROUP_BY_REPRESENTATION),
        )

    def _apply_default_view(self) -> None:
        settings = self._get_default_view_settings()
        self._view_bindings.apply(settings)
        sort_column = [column.key for column in self._model.columns].index(
            DEFAULT_SORT_KEY
        )
        self._view.header().setSortIndicator(
            sort_column, QtCore.Qt.SortOrder.AscendingOrder
        )
        self._on_column_state_changed()

    def _on_view_applied(self, view: object) -> None:
        if isinstance(view, View):
            self._sync_applied_view()

    def _sync_applied_view(self) -> None:
        """Sync widgets the view bindings don't own with applied view."""
        self._customize_btn.set_row_height(
            self._view.row_height() or DEFAULT_ROW_HEIGHT
        )
        group_by = (
            self._view_bindings._last_grouping.group_by or GROUP_BY_NONE
        )
        self._group_by_menu.set_options(GROUP_BY_OPTIONS, group_by)
        if group_by != self._group_by:
            self._set_group_by(group_by)
        self._on_column_state_changed()

    def _on_view_binding_error(
        self, stage: str, exc: BaseException
    ) -> None:
        log.warning("View binding %s failed: %s", stage, exc)

    @staticmethod
    def _get_current_user() -> str:
        try:
            return get_ayon_username()
        except Exception:
            log.debug("Could not get current user name", exc_info=True)
            return ""

    # --- Definitions ---
    @staticmethod
    def _create_columns(controller, delegates) -> list[TableColumn]:
        columns = [
            TableColumn(
                "thumbnail", "Thumbnail", width=46, icon="image",
                sortable=False, filterable=False,
                delegate=delegates["thumbnail"],
            ),
            TableColumn(
                "label", "Label", width=260, icon="label",
                tree_position=True, filterable=False,
            ),
            TableColumn(
                "productName", "Product", width=120, icon="inventory_2",
                delegate=delegates["productName"],
            ),
            TableColumn("version", "Version", width=90, icon="history"),
            TableColumn(
                "status", "Status", width=110, icon="arrow_circle_right",
                delegate=delegates["status"],
            ),
            TableColumn("count", "Count", width=48, icon="tag"),
            TableColumn(
                "productType", "Product Type", width=110, icon="category"
            ),
            TableColumn(
                "author", "Author", width=120, icon="person",
                delegate=delegates["author"],
            ),
            TableColumn(
                "createdAt", "Time", width=130, icon="schedule",
                delegate=delegates["createdAt"],
            ),
            TableColumn(
                "folderPath", "Folder", width=170, icon="folder",
                delegate=delegates["folderPath"],
            ),
            TableColumn(
                "representation", "Representation", width=120,
                icon="view_in_ar",
            ),
            TableColumn(
                "productGroup", "Product Group", width=130,
                icon="workspaces",
            ),
            TableColumn(
                "sceneIdentifier", "Scene Identifier", width=200,
                icon="fingerprint",
            ),
            TableColumn(
                "comment", "Version Comment", width=180, icon="comment"
            ),
        ]
        if controller.is_sitesync_enabled():
            columns.extend([
                TableColumn(
                    "activeSite", "Active Site", width=100, icon="computer"
                ),
                TableColumn(
                    "remoteSite", "Remote Site", width=100, icon="cloud"
                ),
            ])
        columns.extend([
            TableColumn(
                "productTags", "Product Tags", width=140, icon="local_offer",
                delegate=delegates["tags"],
            ),
            TableColumn(
                "versionTags", "Version Tags", width=140, icon="local_offer",
                delegate=delegates["tags"],
            ),
            TableColumn("loader", "Loader", width=160, icon="input"),
            TableColumn("project_name", "Project", width=120, icon="map"),
        ])

        for scope, definitions in (
            controller.get_attribute_definitions().items()
        ):
            entity = scope.capitalize()
            for name, data in definitions.items():
                if (scope, name) in (
                    ("product", "productGroup"), ("version", "comment")
                ):
                    continue
                attr_type = data.get("type")
                columns.append(TableColumn(
                    f"attr:{scope}:{name}",
                    f"{entity} {data.get('title') or name}",
                    width=120,
                    icon=get_attribute_icon(
                        name, attr_type, bool(data.get("enum"))
                    ),
                    entity=entity,
                    delegate=(
                        delegates["boolean"]
                        if attr_type == "boolean"
                        else None
                    ),
                ))
        return columns

    @staticmethod
    def _create_filters(controller) -> list[FilterEntry]:
        status_options = [
            ValueOption(
                status_item.name,
                status_item.name,
                icon=status_item.icon,
                color=status_item.color,
                filled=True,
                short_label=status_item.short,
            )
            for status_item in controller.get_project_status_items()
        ]
        return [
            FilterEntry("text", "Text", icon="search", text_search=True),
            FilterEntry(
                "productName", "Product", icon="inventory_2",
                text_search=True,
            ),
            FilterEntry(
                "productType", "Product Type", icon="category",
                allows_custom_values=True,
            ),
            FilterEntry(
                "folderPath", "Folder", icon="folder", text_search=True
            ),
            FilterEntry(
                "representation", "Representation", icon="view_in_ar",
                allows_custom_values=True,
            ),
            FilterEntry(
                "status", "Status", options=status_options,
                icon="arrow_circle_right",
            ),
            FilterEntry(
                OUTDATED_FILTER_KEY, "Outdated", options=["Yes", "No"],
                icon="history", single_select=True,
            ),
            FilterEntry(
                "productGroup", "Product Group", icon="workspaces",
                show_has_value_filters=True,
            ),
            FilterEntry("loader", "Loader", icon="input"),
        ]
