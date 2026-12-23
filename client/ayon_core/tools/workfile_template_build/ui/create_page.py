"""Three-column Create page for placeholders and presets."""

from __future__ import annotations

from typing import Any, Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.ui.components import (
    AYButton,
    AYContainer,
    AYLabel,
    AYLineEdit,
    AYTreeView,
)
from ayon_core.ui.components.tree_view import TreeViewItemDelegate
from ayon_core.ui.style_types import get_ayon_style

from ..abstract import (
    PlaceholderItemInfo,
    PlaceholderPluginItem,
    PlaceholderPresetItem,
)
from .placeholders_widget import PlaceholdersWidget
from .utils import (
    CELL_PADDING,
    COLUMN_PADDING,
    CREATE_ICON,
    get_placeholder_icon,
)

CATEGORY_ID_ROLE = QtCore.Qt.UserRole + 1
PRESET_ITEM_ROLE = QtCore.Qt.UserRole + 2
IS_CUSTOM_ROLE = QtCore.Qt.UserRole + 3


class _ListItemDelegate(TreeViewItemDelegate):
    """Tree delegate with horizontal padding aligned with headers."""

    def _tv_styles(self) -> dict[str, dict]:
        if self._styles_cache is None:
            styles = super()._tv_styles()
            base_style = dict(styles.get("base", {}))
            vertical_padding = base_style.get("item-padding", [1, 2])[0]
            base_style["item-padding"] = [vertical_padding, CELL_PADDING]
            self._styles_cache = dict(styles, base=base_style)
        return self._styles_cache


def _make_tree_view(
    parent: QtWidgets.QWidget,
    show_header: bool = True,
) -> AYTreeView:
    """Create a configured flat list tree view."""
    view = AYTreeView(parent, variant=AYTreeView.Variants.Low)
    view.setItemDelegate(
        _ListItemDelegate(
            parent=view,
            style_model=get_ayon_style().model,
            variant=AYTreeView.Variants.Low.value,
        )
    )
    view.setRootIsDecorated(False)
    view.setAlternatingRowColors(False)
    view.setUniformRowHeights(True)
    view.setHeaderHidden(not show_header)
    view.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
    view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    view.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    return view


class CreatePlaceholdersPage(AYContainer):
    """Three-column Create page matching the Publisher Create layout.

    Left column lists placeholder categories (Load, Set Context Settings,
    Run Python Script, ...). Middle column lists default presets for the
    chosen category (current folder, linked folders, host defaults). Right
    column shows placeholders already created in the scene.
    """

    preset_create_requested = QtCore.Signal(object)
    preset_configure_requested = QtCore.Signal(object)
    custom_create_requested = QtCore.Signal(str)
    edit_placeholder_requested = QtCore.Signal(str)
    select_in_scene_requested = QtCore.Signal(str)
    run_requested = QtCore.Signal(str)
    delete_requested = QtCore.Signal(str)
    refresh_requested = QtCore.Signal()

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        margin: int = 10,
        splitter_width: int = 6,
    ):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
        )

        # --- Left column: Placeholder categories ---
        categories_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=margin,
            layout_spacing=6,
        )
        cat_header = AYContainer(
            categories_panel,
            layout=AYContainer.Layout.HBox,
            layout_spacing=6,
        )
        cat_title = AYLabel("Categories", parent=cat_header, bold=True)
        cat_count = AYLabel(parent=cat_header, dim=True)
        cat_header.add_widget(cat_title)
        cat_header.add_widget(cat_count)
        cat_header.addStretch(1)

        cat_model = QtGui.QStandardItemModel()
        cat_model.setHorizontalHeaderLabels(["Category"])
        cat_view = _make_tree_view(categories_panel, show_header=False)
        cat_view.setModel(cat_model)

        categories_panel.add_widget(cat_header)
        categories_panel.add_widget(cat_view, stretch=1)

        # --- Middle column: Default presets ---
        presets_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=margin,
            layout_spacing=6,
        )
        presets_header = AYContainer(
            presets_panel,
            layout=AYContainer.Layout.HBox,
            layout_spacing=6,
        )
        presets_title = AYLabel(
            "Default Presets", parent=presets_header, bold=True
        )
        presets_count = AYLabel(parent=presets_header, dim=True)
        presets_loading_label = AYLabel(
            "Loading...", parent=presets_header, dim=True
        )
        presets_loading_label.setVisible(False)
        presets_header.add_widget(presets_title)
        presets_header.add_widget(presets_count)
        presets_header.addStretch(1)
        presets_header.add_widget(presets_loading_label)

        presets_filter = AYLineEdit(
            presets_panel,
            placeholder="Filter presets...",
            variant=AYLineEdit.Variants.Search_Field,
        )

        presets_model = QtGui.QStandardItemModel()
        presets_model.setHorizontalHeaderLabels(["Preset", "Scope"])
        presets_proxy = QtCore.QSortFilterProxyModel()
        presets_proxy.setSourceModel(presets_model)
        presets_proxy.setFilterCaseSensitivity(QtCore.Qt.CaseInsensitive)
        presets_proxy.setFilterKeyColumn(-1)

        presets_view = _make_tree_view(presets_panel, show_header=True)
        presets_view.setModel(presets_proxy)
        presets_header_view = presets_view.header()
        presets_header_view.setStretchLastSection(False)
        presets_header_view.setSectionResizeMode(
            0, QtWidgets.QHeaderView.Stretch
        )
        presets_header_view.setSectionResizeMode(
            1, QtWidgets.QHeaderView.Fixed
        )

        preset_desc_label = AYLabel("", parent=presets_panel, dim=True)
        preset_desc_label.setWordWrap(True)

        presets_footer = AYContainer(
            presets_panel,
            layout=AYContainer.Layout.HBox,
            layout_spacing=6,
        )
        configure_btn = AYButton(
            "Configure...",
            parent=presets_footer,
            variant=AYButton.Variants.Surface,
            icon="tune",
            tooltip="Open this preset in Settings before creating.",
        )
        create_btn = AYButton(
            "Create",
            parent=presets_footer,
            variant=AYButton.Variants.Filled,
            icon=CREATE_ICON,
            tooltip="Create a placeholder from the selected preset.",
        )
        configure_btn.setEnabled(False)
        create_btn.setEnabled(False)
        presets_footer.addStretch(1)
        presets_footer.add_widget(configure_btn)
        presets_footer.add_widget(create_btn)

        presets_panel.add_widget(presets_header)
        presets_panel.add_widget(presets_filter)
        presets_panel.add_widget(presets_view, stretch=1)
        presets_panel.add_widget(preset_desc_label)
        presets_panel.add_widget(presets_footer)

        # --- Right column: Created placeholders ---
        created_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=margin,
            layout_spacing=6,
        )
        created_placeholders = PlaceholdersWidget(
            created_panel,
            show_add_button=False,
            title="Created Placeholders",
            double_click_to_select=False,
        )
        created_footer = AYContainer(
            created_panel,
            layout=AYContainer.Layout.HBox,
            layout_spacing=6,
        )
        edit_settings_btn = AYButton(
            "Edit Settings",
            parent=created_footer,
            variant=AYButton.Variants.Surface,
            icon="tune",
            tooltip="Open the selected placeholder on the Settings page.",
        )
        edit_settings_btn.setEnabled(False)
        created_footer.addStretch(1)
        created_footer.add_widget(edit_settings_btn)

        created_panel.add_widget(created_placeholders, stretch=1)
        created_panel.add_widget(created_footer)

        # --- Three-column splitter ---
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        splitter.setHandleWidth(splitter_width)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(categories_panel)
        splitter.addWidget(presets_panel)
        splitter.addWidget(created_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 1)
        splitter.setSizes([240, 480, 430])
        self.add_widget(splitter, stretch=1)

        # --- Signals ---
        cat_view.selection_changed.connect(self._on_category_changed)
        presets_filter.textChanged.connect(self._on_preset_filter_changed)
        presets_view.selection_changed.connect(self._on_preset_selection_changed)
        presets_view.doubleClicked.connect(self._on_preset_double_clicked)
        create_btn.clicked.connect(self._on_create_clicked)
        configure_btn.clicked.connect(self._on_configure_clicked)
        created_placeholders.selection_changed.connect(
            self._on_created_selection_changed
        )
        created_placeholders.item_double_clicked.connect(
            self.edit_placeholder_requested
        )
        created_placeholders.select_in_scene_requested.connect(
            self.select_in_scene_requested
        )
        created_placeholders.run_requested.connect(self.run_requested)
        created_placeholders.delete_requested.connect(self.delete_requested)
        created_placeholders.refresh_requested.connect(self.refresh_requested)
        edit_settings_btn.clicked.connect(self._on_edit_settings_clicked)

        self._cat_model = cat_model
        self._cat_view = cat_view
        self._cat_count_label = cat_count
        self._presets_model = presets_model
        self._presets_proxy = presets_proxy
        self._presets_view = presets_view
        self._presets_count_label = presets_count
        self._presets_loading_label = presets_loading_label
        self._presets_filter = presets_filter
        self._preset_desc_label = preset_desc_label
        self._configure_btn = configure_btn
        self._create_btn = create_btn
        self._created_placeholders = created_placeholders
        self._edit_settings_btn = edit_settings_btn
        self._splitter = splitter

        self._plugin_items: list[PlaceholderPluginItem] = []
        self._preset_items: list[PlaceholderPresetItem] = []
        self._selected_plugin_id: Optional[str] = None
        self._builder_available = True
        self._user_selected_preset = False
        self._restoring_preset_selection = False

    def set_plugin_items(
        self, plugin_items: list[PlaceholderPluginItem]
    ) -> None:
        """Populate left column with available placeholder categories."""
        self._plugin_items = list(plugin_items)
        previous_id = self.get_selected_category()
        self._created_placeholders.set_plugin_items(plugin_items)

        self._cat_model.invisibleRootItem().removeRows(
            0, self._cat_model.rowCount()
        )
        for plugin_item in plugin_items:
            row_item = QtGui.QStandardItem(plugin_item.label)
            row_item.setEditable(False)
            row_item.setData(plugin_item.identifier, CATEGORY_ID_ROLE)
            icon = get_placeholder_icon(plugin_item.icon)
            if icon is not None:
                row_item.setIcon(icon)
            self._cat_model.appendRow([row_item])

        self._cat_count_label.setText(
            str(len(plugin_items)) if plugin_items else ""
        )
        target_id = previous_id
        if not any(item.identifier == target_id for item in plugin_items):
            target_id = plugin_items[0].identifier if plugin_items else None
        self.select_category(target_id)
        self._populate_presets()

    def set_preset_items(
        self, preset_items: list[PlaceholderPresetItem]
    ) -> None:
        """Set discovered and default presets displayed in middle column."""
        self._preset_items = list(preset_items)
        self._populate_presets()

    def set_presets_loading(self, loading: bool) -> None:
        """Show or hide subtle loading indicator while discovering presets."""
        self._presets_loading_label.setVisible(loading)

    def set_placeholder_items(
        self, placeholder_items: list[PlaceholderItemInfo]
    ) -> None:
        """Update right column list of created placeholders."""
        self._created_placeholders.set_placeholder_items(placeholder_items)
        self._on_created_selection_changed()

    def set_error(self, message: Optional[str]) -> None:
        """Show placeholder collection errors in the created list."""
        self._created_placeholders.set_error(message)

    def set_builder_available(self, available: bool) -> None:
        """Enable or disable creation controls when host builder is missing."""
        self._builder_available = available
        self._update_action_state()

    def get_selected_category(self) -> Optional[str]:
        """Return currently selected placeholder plugin identifier."""
        index = self._cat_view.currentIndex()
        if index.isValid():
            return index.data(CATEGORY_ID_ROLE)
        return self._selected_plugin_id

    def select_category(self, plugin_identifier: Optional[str]) -> None:
        """Select a category row by plugin identifier."""
        self._selected_plugin_id = plugin_identifier
        selection_model = self._cat_view.selectionModel()
        if plugin_identifier is None:
            selection_model.clearSelection()
            return
        for row in range(self._cat_model.rowCount()):
            item = self._cat_model.item(row, 0)
            if item.data(CATEGORY_ID_ROLE) == plugin_identifier:
                idx = self._cat_model.indexFromItem(item)
                selection_model.setCurrentIndex(
                    idx,
                    QtCore.QItemSelectionModel.ClearAndSelect
                    | QtCore.QItemSelectionModel.Rows,
                )
                return

    def _on_category_changed(self, *_args) -> None:
        self._selected_plugin_id = self.get_selected_category()
        self._user_selected_preset = False
        self._populate_presets()

    def _populate_presets(self) -> None:
        was_user_selected = self._user_selected_preset
        prev_preset, prev_is_custom = self._selected_preset_payload()
        if prev_preset is not None:
            prev_key: Any = (
                "preset",
                prev_preset.plugin_identifier,
                prev_preset.label,
                prev_preset.group,
            )
        elif prev_is_custom:
            prev_key = ("custom",)
        else:
            prev_key = None

        category_id = self.get_selected_category()
        plugin_item = next(
            (p for p in self._plugin_items if p.identifier == category_id),
            None,
        )
        self._restoring_preset_selection = True
        try:
            self._presets_model.invisibleRootItem().removeRows(
                0, self._presets_model.rowCount()
            )
            if plugin_item is None:
                self._presets_count_label.setText("")
                self._update_action_state()
                return

            matching = [
                preset
                for preset in self._preset_items
                if preset.plugin_identifier == category_id
            ]
            has_blank_default = any(not preset.data for preset in matching)
            scopes = ["Scope"] if has_blank_default else ["Scope", "Custom"]
            # Append a blank/custom entry at the top only when the category has
            # no blank default preset (for example Load plugins with pre-filled
            # presets or plugins exposing no presets).
            if not has_blank_default:
                custom_name_item = QtGui.QStandardItem(
                    f"Custom {plugin_item.label}..."
                )
                custom_scope_item = QtGui.QStandardItem("Custom")
                custom_icon = get_placeholder_icon(plugin_item.icon)
                if custom_icon is not None:
                    custom_name_item.setIcon(custom_icon)
                custom_tooltip = (
                    "Create a custom placeholder and configure all options."
                )
                for item in (custom_name_item, custom_scope_item):
                    item.setEditable(False)
                    item.setToolTip(custom_tooltip)
                    item.setData(None, PRESET_ITEM_ROLE)
                    item.setData(True, IS_CUSTOM_ROLE)
                self._presets_model.appendRow(
                    [custom_name_item, custom_scope_item]
                )

            for preset in matching:
                scope = preset.group or "Default"
                scopes.append(scope)
                name_item = QtGui.QStandardItem(preset.label)
                scope_item = QtGui.QStandardItem(scope)
                icon = get_placeholder_icon(preset.icon)
                if icon is not None:
                    name_item.setIcon(icon)
                tooltip = preset.label
                if preset.description:
                    tooltip = f"{preset.label}\n{preset.description}"
                for item in (name_item, scope_item):
                    item.setEditable(False)
                    item.setToolTip(tooltip)
                    item.setData(preset, PRESET_ITEM_ROLE)
                    item.setData(False, IS_CUSTOM_ROLE)
                self._presets_model.appendRow([name_item, scope_item])

            metrics = self._presets_view.fontMetrics()
            scope_width = max(metrics.horizontalAdvance(s) for s in scopes)
            self._presets_view.header().resizeSection(
                1, max(120, scope_width + COLUMN_PADDING)
            )
            restored_index = None
            if was_user_selected and prev_key is not None:
                for row in range(self._presets_proxy.rowCount()):
                    idx = self._presets_proxy.index(row, 0)
                    row_preset = idx.data(PRESET_ITEM_ROLE)
                    row_is_custom = bool(idx.data(IS_CUSTOM_ROLE))
                    if row_preset is not None:
                        row_key: Any = (
                            "preset",
                            row_preset.plugin_identifier,
                            row_preset.label,
                            row_preset.group,
                        )
                    elif row_is_custom:
                        row_key = ("custom",)
                    else:
                        row_key = None
                    if row_key == prev_key:
                        restored_index = idx
                        break
            if restored_index is not None:
                self._presets_view.setCurrentIndex(restored_index)
            elif self._presets_proxy.rowCount() > 0:
                default_index = self._presets_proxy.index(0, 0)
                for row in range(self._presets_proxy.rowCount()):
                    idx = self._presets_proxy.index(row, 0)
                    if not idx.data(IS_CUSTOM_ROLE):
                        default_index = idx
                        break
                self._presets_view.setCurrentIndex(default_index)
        finally:
            self._restoring_preset_selection = False
        self._update_presets_count()
        self._update_action_state()

    def _on_preset_filter_changed(self, text: str) -> None:
        self._presets_proxy.setFilterFixedString(text)
        self._update_presets_count()
        self._update_action_state()

    def _update_presets_count(self) -> None:
        total = self._presets_model.rowCount()
        visible = self._presets_proxy.rowCount()
        if not total:
            self._presets_count_label.setText("")
        elif self._presets_filter.text():
            self._presets_count_label.setText(f"{visible} of {total}")
        else:
            self._presets_count_label.setText(str(total))

    def _selected_preset_payload(
        self,
    ) -> tuple[Optional[PlaceholderPresetItem], bool]:
        index = self._presets_view.currentIndex()
        if not index.isValid():
            return None, False
        return (
            index.data(PRESET_ITEM_ROLE),
            bool(index.data(IS_CUSTOM_ROLE)),
        )

    def _on_preset_selection_changed(self, *_args) -> None:
        if not self._restoring_preset_selection:
            self._user_selected_preset = True
        self._update_action_state()

    def _update_action_state(self) -> None:
        preset, is_custom = self._selected_preset_payload()
        if is_custom:
            self._create_btn.setText("Create custom...")
            self._create_btn.setEnabled(self._builder_available)
            self._configure_btn.setEnabled(False)
            self._preset_desc_label.setText(
                "Create a custom placeholder and configure all options."
            )
        elif preset is not None:
            self._create_btn.setText("Create")
            self._create_btn.setEnabled(self._builder_available)
            self._configure_btn.setEnabled(self._builder_available)
            self._preset_desc_label.setText(preset.description)
        else:
            self._create_btn.setText("Create")
            self._create_btn.setEnabled(False)
            self._configure_btn.setEnabled(False)
            self._preset_desc_label.setText("")

    def _on_create_clicked(self) -> None:
        self._trigger_create(configure=False)

    def _on_configure_clicked(self) -> None:
        self._trigger_create(configure=True)

    def _on_preset_double_clicked(self, index: QtCore.QModelIndex) -> None:
        if not index.isValid():
            return
        self._trigger_create(configure=False)

    def _trigger_create(self, configure: bool) -> None:
        if not self._builder_available:
            return
        preset, is_custom = self._selected_preset_payload()
        if preset is not None:
            if configure:
                self.preset_configure_requested.emit(preset)
            else:
                self.preset_create_requested.emit(preset)
        elif is_custom:
            category_id = self.get_selected_category()
            if category_id:
                self.custom_create_requested.emit(category_id)

    def _on_created_selection_changed(self, *_args) -> None:
        ident = self._created_placeholders.get_selected_identifier()
        self._edit_settings_btn.setEnabled(ident is not None)

    def _on_edit_settings_clicked(self) -> None:
        ident = self._created_placeholders.get_selected_identifier()
        if ident is not None:
            self.edit_placeholder_requested.emit(ident)
