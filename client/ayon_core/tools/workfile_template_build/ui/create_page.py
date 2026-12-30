"""Two-column Create page for grouped placeholders and presets."""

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
from .guide_widget import PlaceholderGuideWidget
from .placeholders_widget import PlaceholdersWidget
from .utils import (
    CELL_PADDING,
    CREATE_ICON,
    DIVIDER_COLOR,
    get_palette_color,
    get_placeholder_icon,
)

PRESET_ITEM_ROLE = QtCore.Qt.UserRole + 1
IS_CUSTOM_ROLE = QtCore.Qt.UserRole + 2
CUSTOM_PLUGIN_ID_ROLE = QtCore.Qt.UserRole + 3
IS_GROUP_ROLE = QtCore.Qt.UserRole + 4

OTHER_PLACEHOLDERS_GROUP = "Other placeholders"
GROUP_SEPARATOR_SPACE = 10
CREATE_SPLITTER_OBJECT_NAME = "CreatePlaceholdersSplitter"


class _ListItemDelegate(TreeViewItemDelegate):
    """Tree delegate with horizontal padding and category separators."""

    def _tv_styles(self) -> dict[str, dict]:
        if self._styles_cache is None:
            styles = super()._tv_styles()
            base_style = dict(styles.get("base", {}))
            vertical_padding = base_style.get("item-padding", [1, 2])[0]
            base_style["item-padding"] = [vertical_padding, CELL_PADDING]
            self._styles_cache = dict(styles, base=base_style)
        return self._styles_cache

    @staticmethod
    def _needs_separator(index: QtCore.QModelIndex) -> bool:
        return bool(index.data(IS_GROUP_ROLE)) and index.row() > 0

    def sizeHint(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
    ) -> QtCore.QSize:
        size = super().sizeHint(option, index)
        if self._needs_separator(index):
            return QtCore.QSize(
                size.width(), size.height() + GROUP_SEPARATOR_SPACE
            )
        return size

    def paint(
        self,
        painter: QtGui.QPainter,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
    ) -> None:
        if self._needs_separator(index):
            y = option.rect.top() + GROUP_SEPARATOR_SPACE // 2
            painter.save()
            divider = QtGui.QColor(get_palette_color(DIVIDER_COLOR))
            painter.setPen(QtGui.QPen(divider, 1))
            painter.drawLine(
                option.rect.left() + CELL_PADDING,
                y,
                option.rect.right() - CELL_PADDING,
                y,
            )
            painter.restore()
            shifted = QtWidgets.QStyleOptionViewItem(option)
            shifted.rect = option.rect.adjusted(0, GROUP_SEPARATOR_SPACE, 0, 0)
            super().paint(painter, shifted, index)
            return
        super().paint(painter, option, index)


def _make_tree_view(parent: QtWidgets.QWidget) -> AYTreeView:
    """Create a configured grouped tree view."""
    view = AYTreeView(parent, variant=AYTreeView.Variants.Low)
    view.setItemDelegate(
        _ListItemDelegate(
            parent=view,
            style_model=get_ayon_style().model,
            variant=AYTreeView.Variants.Low.value,
        )
    )
    view.setRootIsDecorated(True)
    view.setIndentation(16)
    view.setItemsExpandable(True)
    view.setExpandsOnDoubleClick(False)
    view.setAlternatingRowColors(False)
    view.setUniformRowHeights(False)
    view.setHeaderHidden(True)
    view.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
    view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    view.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    return view


def _make_group_item(label: str) -> QtGui.QStandardItem:
    """Create a non-selectable bold section header item."""
    item = QtGui.QStandardItem(label)
    font = item.font()
    font.setBold(True)
    item.setFont(font)
    item.setFlags(QtCore.Qt.ItemIsEnabled)
    item.setEditable(False)
    item.setData(None, PRESET_ITEM_ROLE)
    item.setData(False, IS_CUSTOM_ROLE)
    item.setData(None, CUSTOM_PLUGIN_ID_ROLE)
    item.setData(True, IS_GROUP_ROLE)
    return item


def _make_preset_item(preset: PlaceholderPresetItem) -> QtGui.QStandardItem:
    """Create a selectable preset leaf item."""
    plugin_label = preset.plugin_label or ""
    item = QtGui.QStandardItem(preset.label)
    icon = get_placeholder_icon(preset.icon)
    if icon is not None:
        item.setIcon(icon)
    title = (
        f"{plugin_label} \u2014 {preset.label}"
        if plugin_label and plugin_label != preset.label
        else preset.label
    )
    if preset.group and preset.description:
        tooltip = f"{title}\n{preset.group} \u00b7 {preset.description}"
    elif preset.description or preset.group:
        tooltip = f"{title}\n{preset.description or preset.group}"
    else:
        tooltip = title
    item.setEditable(False)
    item.setToolTip(tooltip)
    item.setData(preset, PRESET_ITEM_ROLE)
    item.setData(False, IS_CUSTOM_ROLE)
    item.setData(None, CUSTOM_PLUGIN_ID_ROLE)
    item.setData(False, IS_GROUP_ROLE)
    return item


def _make_custom_item(
    plugin_item: PlaceholderPluginItem,
    label: Optional[str] = None,
    description: str = "",
) -> QtGui.QStandardItem:
    """Create a selectable create-mode leaf item for a plugin."""
    item = QtGui.QStandardItem(label or f"Custom {plugin_item.label}...")
    icon = get_placeholder_icon(plugin_item.icon)
    if icon is not None:
        item.setIcon(icon)
    item.setEditable(False)
    item.setToolTip(
        description
        or "Configure options and create this placeholder."
    )
    item.setData(None, PRESET_ITEM_ROLE)
    item.setData(True, IS_CUSTOM_ROLE)
    item.setData(plugin_item.identifier, CUSTOM_PLUGIN_ID_ROLE)
    item.setData(False, IS_GROUP_ROLE)
    return item


class CreatePlaceholdersPage(AYContainer):
    """Two-column Create page with grouped presets and created placeholders.

    Left column lists context-discovered presets and other/custom placeholder
    plugins in collapsible groups (omitting empty groups). Right column shows
    placeholders already created in the scene.
    """

    preset_create_requested = QtCore.Signal(object)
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

        # --- Left column: Grouped presets & placeholder plugins ---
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
        presets_title = AYLabel("Create", parent=presets_header, bold=True)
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
        presets_model.setHorizontalHeaderLabels(["Preset"])
        presets_proxy = QtCore.QSortFilterProxyModel()
        presets_proxy.setSourceModel(presets_model)
        presets_proxy.setFilterCaseSensitivity(QtCore.Qt.CaseInsensitive)
        presets_proxy.setFilterKeyColumn(0)
        presets_proxy.setRecursiveFilteringEnabled(True)

        presets_view = _make_tree_view(presets_panel)
        presets_view.setModel(presets_proxy)

        preset_desc_label = AYLabel("", parent=presets_panel, dim=True)
        preset_desc_label.setWordWrap(True)

        presets_footer = AYContainer(
            presets_panel,
            layout=AYContainer.Layout.HBox,
            layout_spacing=6,
        )
        create_btn = AYButton(
            "Create",
            parent=presets_footer,
            variant=AYButton.Variants.Filled,
            icon=CREATE_ICON,
            tooltip="Create a placeholder from the selected preset.",
        )
        create_btn.setEnabled(False)
        presets_footer.addStretch(1)
        presets_footer.add_widget(create_btn)

        presets_panel.add_widget(presets_header)
        presets_panel.add_widget(presets_filter)
        presets_panel.add_widget(presets_view, stretch=1)
        presets_panel.add_widget(preset_desc_label)
        presets_panel.add_widget(presets_footer)

        # --- Right column: Empty guide or created placeholders ---
        created_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=margin,
            layout_spacing=6,
        )
        created_stack = QtWidgets.QStackedWidget(created_panel)
        created_guide = PlaceholderGuideWidget(
            created_stack,
            show_add_pointer=False,
            show_go_to_create=False,
        )
        created_guide.set_guide(False)

        created_list_panel = AYContainer(
            created_stack,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
            layout_spacing=6,
        )
        created_placeholders = PlaceholdersWidget(
            created_list_panel,
            show_add_button=False,
            title="Placeholders",
            double_click_to_select=False,
        )
        created_footer = AYContainer(
            created_list_panel,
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

        created_list_panel.add_widget(created_placeholders, stretch=1)
        created_list_panel.add_widget(created_footer)

        created_stack.addWidget(created_guide)
        created_stack.addWidget(created_list_panel)
        created_panel.add_widget(created_stack, stretch=1)

        # --- Two-column splitter ---
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        splitter.setObjectName(CREATE_SPLITTER_OBJECT_NAME)
        splitter.setHandleWidth(splitter_width)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(presets_panel)
        splitter.addWidget(created_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([560, 440])
        self.add_widget(splitter, stretch=1)

        # --- Signals ---
        presets_filter.textChanged.connect(self._on_preset_filter_changed)
        presets_view.selection_changed.connect(
            self._on_preset_selection_changed
        )
        presets_view.doubleClicked.connect(self._on_preset_double_clicked)
        create_btn.clicked.connect(self._on_create_clicked)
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

        self._presets_model = presets_model
        self._presets_proxy = presets_proxy
        self._presets_view = presets_view
        self._presets_count_label = presets_count
        self._presets_loading_label = presets_loading_label
        self._presets_filter = presets_filter
        self._preset_desc_label = preset_desc_label
        self._create_btn = create_btn
        self._created_stack = created_stack
        self._created_guide = created_guide
        self._created_list_panel = created_list_panel
        self._created_placeholders = created_placeholders
        self._edit_settings_btn = edit_settings_btn
        self._splitter = splitter

        self._plugin_items: list[PlaceholderPluginItem] = []
        self._preset_items: list[PlaceholderPresetItem] = []
        self._builder_available = True
        self._has_placeholders = False
        self._error_message: Optional[str] = None
        self._user_selected_preset = False
        self._restoring_preset_selection = False
        self._update_created_stack()

    def set_plugin_items(
        self, plugin_items: list[PlaceholderPluginItem]
    ) -> None:
        """Set available placeholder plugins."""
        self._plugin_items = list(plugin_items)
        self._created_placeholders.set_plugin_items(plugin_items)
        self._populate_presets()

    def set_preset_items(
        self, preset_items: list[PlaceholderPresetItem]
    ) -> None:
        """Set discovered and starter presets displayed in the left column."""
        self._preset_items = list(preset_items)
        self._populate_presets()

    def set_presets_loading(self, loading: bool) -> None:
        """Show or hide subtle loading indicator while discovering presets."""
        self._presets_loading_label.setVisible(loading)

    def set_placeholder_items(
        self, placeholder_items: list[PlaceholderItemInfo]
    ) -> None:
        """Update right column list of created placeholders."""
        self._has_placeholders = bool(placeholder_items)
        self._created_placeholders.set_placeholder_items(placeholder_items)
        self._update_created_stack()
        self._on_created_selection_changed()

    def set_error(self, message: Optional[str]) -> None:
        """Show placeholder collection errors in the created list."""
        self._error_message = message
        self._created_placeholders.set_error(message)
        self._update_created_stack()

    def _update_created_stack(self) -> None:
        """Show onboarding guide when there are no placeholders or errors."""
        show_list = self._has_placeholders or bool(self._error_message)
        self._created_stack.setCurrentWidget(
            self._created_list_panel if show_list else self._created_guide
        )

    def set_builder_available(self, available: bool) -> None:
        """Enable or disable creation controls when host builder is missing."""
        self._builder_available = available
        self._update_action_state()

    def _populate_presets(self) -> None:
        was_user_selected = self._user_selected_preset
        prev_preset, prev_is_custom, prev_custom_id = (
            self._selected_preset_payload()
        )
        if prev_preset is not None:
            prev_key: Any = (
                "preset",
                prev_preset.plugin_identifier,
                prev_preset.label,
                prev_preset.group,
            )
        elif prev_is_custom:
            prev_key = ("custom", prev_custom_id)
        else:
            prev_key = None

        self._restoring_preset_selection = True
        try:
            self._presets_model.invisibleRootItem().removeRows(
                0, self._presets_model.rowCount()
            )
            if not self._plugin_items and not self._preset_items:
                self._presets_count_label.setText("")
                self._update_action_state()
                return

            context_groups: dict[
                tuple[str, str], list[QtGui.QStandardItem]
            ] = {}
            blank_defaults_by_plugin: dict[
                str, list[PlaceholderPresetItem]
            ] = {}

            for preset in self._preset_items:
                group = preset.group or "Default"
                plugin_label = preset.plugin_label or ""
                if group == "Default":
                    if not preset.data:
                        blank_defaults_by_plugin.setdefault(
                            preset.plugin_identifier, []
                        ).append(preset)
                else:
                    context_groups.setdefault(
                        (plugin_label, group), []
                    ).append(_make_preset_item(preset))

            other_items: list[QtGui.QStandardItem] = []
            for plugin_item in self._plugin_items:
                blanks = blank_defaults_by_plugin.pop(
                    plugin_item.identifier, []
                )
                if blanks:
                    for preset in blanks:
                        other_items.append(
                            _make_custom_item(
                                plugin_item,
                                label=preset.label,
                                description=preset.description,
                            )
                        )
                else:
                    other_items.append(_make_custom_item(plugin_item))
            # Include any remaining blank defaults for plugins not in
            # self._plugin_items (e.g. defensive fallback in tests).
            for blanks in blank_defaults_by_plugin.values():
                for preset in blanks:
                    other_items.append(_make_preset_item(preset))

            sections: list[tuple[str, list[QtGui.QStandardItem]]] = []
            for (plugin_label, group_name), items in context_groups.items():
                if items:
                    header = (
                        f"{plugin_label} \u2014 {group_name}"
                        if plugin_label
                        else group_name
                    )
                    sections.append((header, items))
            if other_items:
                sections.append((OTHER_PLACEHOLDERS_GROUP, other_items))

            for group_name, items in sections:
                group_item = _make_group_item(group_name)
                for child in items:
                    group_item.appendRow([child])
                self._presets_model.appendRow([group_item])

            self._presets_view.expandAll()

            restored_index = None
            first_leaf = None
            first_non_custom = None
            for group_row in range(self._presets_proxy.rowCount()):
                group_idx = self._presets_proxy.index(group_row, 0)
                for child_row in range(
                    self._presets_proxy.rowCount(group_idx)
                ):
                    idx = self._presets_proxy.index(child_row, 0, group_idx)
                    if first_leaf is None:
                        first_leaf = idx
                    row_is_custom = bool(idx.data(IS_CUSTOM_ROLE))
                    if first_non_custom is None and not row_is_custom:
                        first_non_custom = idx
                    if was_user_selected and prev_key is not None:
                        row_preset = idx.data(PRESET_ITEM_ROLE)
                        if row_preset is not None:
                            row_key: Any = (
                                "preset",
                                row_preset.plugin_identifier,
                                row_preset.label,
                                row_preset.group,
                            )
                        elif row_is_custom:
                            row_key = (
                                "custom",
                                idx.data(CUSTOM_PLUGIN_ID_ROLE),
                            )
                        else:
                            row_key = None
                        if row_key == prev_key:
                            restored_index = idx

            target = restored_index or first_non_custom or first_leaf
            if target is not None:
                self._presets_view.setCurrentIndex(target)
            else:
                self._presets_view.clearSelection()
        finally:
            self._restoring_preset_selection = False
        self._update_presets_count()
        self._update_action_state()

    def _on_preset_filter_changed(self, text: str) -> None:
        self._presets_proxy.setFilterFixedString(text)
        self._presets_view.expandAll()
        self._update_presets_count()
        self._update_action_state()

    @staticmethod
    def _count_leaf_rows(model: QtCore.QAbstractItemModel) -> int:
        count = 0
        for row in range(model.rowCount()):
            group_idx = model.index(row, 0)
            count += model.rowCount(group_idx)
        return count

    def _update_presets_count(self) -> None:
        total = self._count_leaf_rows(self._presets_model)
        visible = self._count_leaf_rows(self._presets_proxy)
        if not total:
            self._presets_count_label.setText("")
        elif self._presets_filter.text():
            self._presets_count_label.setText(f"{visible} of {total}")
        else:
            self._presets_count_label.setText(str(total))

    def _selected_preset_payload(
        self,
    ) -> tuple[Optional[PlaceholderPresetItem], bool, Optional[str]]:
        index = self._presets_view.currentIndex()
        if not index.isValid() or bool(index.data(IS_GROUP_ROLE)):
            return None, False, None
        return (
            index.data(PRESET_ITEM_ROLE),
            bool(index.data(IS_CUSTOM_ROLE)),
            index.data(CUSTOM_PLUGIN_ID_ROLE),
        )

    def _on_preset_selection_changed(self, *_args) -> None:
        if not self._restoring_preset_selection:
            self._user_selected_preset = True
        self._update_action_state()

    def _update_action_state(self) -> None:
        preset, is_custom, _custom_id = self._selected_preset_payload()
        if is_custom:
            self._create_btn.setText("Create...")
            self._create_btn.setEnabled(self._builder_available)
            self._preset_desc_label.setText(
                "Configure options and create this placeholder."
            )
        elif preset is not None:
            self._create_btn.setText("Create")
            self._create_btn.setEnabled(self._builder_available)
            self._preset_desc_label.setText(preset.description)
        else:
            self._create_btn.setText("Create")
            self._create_btn.setEnabled(False)
            self._preset_desc_label.setText("")

    def _on_create_clicked(self) -> None:
        self._trigger_create()

    def _on_preset_double_clicked(self, index: QtCore.QModelIndex) -> None:
        if not index.isValid() or bool(index.data(IS_GROUP_ROLE)):
            return
        self._trigger_create()

    def _trigger_create(self) -> None:
        if not self._builder_available:
            return
        preset, is_custom, custom_plugin_id = self._selected_preset_payload()
        if preset is not None:
            self.preset_create_requested.emit(preset)
        elif is_custom and custom_plugin_id:
            self.custom_create_requested.emit(custom_plugin_id)

    def _on_created_selection_changed(self, *_args) -> None:
        ident = self._created_placeholders.get_selected_identifier()
        self._edit_settings_btn.setEnabled(ident is not None)

    def _on_edit_settings_clicked(self) -> None:
        ident = self._created_placeholders.get_selected_identifier()
        if ident is not None:
            self.edit_placeholder_requested.emit(ident)
