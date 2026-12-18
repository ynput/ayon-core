from __future__ import annotations

import html
import re
import typing
from dataclasses import dataclass, field
from typing import Dict, List, Any

from qtpy import QtWidgets, QtCore

from ayon_core.lib import UILabelDef, UISeparatorDef
from ayon_core.lib.attribute_definitions import (
    AbstractAttrDef,
    BoolDef,
    UnknownDef,
    ButtonDef,
)
from ayon_core.tools.attribute_defs import (
    create_widget_for_attr_def,
    AttributeDefinitionsLabel,
    BaseAttrDefWidget,
)
from ayon_core.tools.utils import set_style_property
from ayon_core.tools.publisher.abstract import (
    AbstractPublisherFrontend,
    PublishAttrDefsInfo,
)
from ayon_core.tools.publisher.constants import INPUTS_LAYOUT_VSPACING
from ayon_core.ui.components import AYLabel
from ayon_core.ui.style_types import get_ayon_style

from .utils import CreateButtonCallback, PublishButtonCallback

if typing.TYPE_CHECKING:
    from typing import Union

ATTR_LABEL_COLUMN_WIDTH = 96
ATTR_ROW_HEIGHT = 24
OPTIONAL_PLUGINS_TITLE = "Optional plug-ins"
SECTION_TITLE_HEIGHT = 30


def setup_attr_grid_layout(layout: QtWidgets.QGridLayout) -> None:
    """Grid of attribute rows used by create and publish options."""
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setColumnStretch(0, 0)
    layout.setColumnStretch(1, 1)
    layout.setColumnMinimumWidth(0, ATTR_LABEL_COLUMN_WIDTH)
    layout.setHorizontalSpacing(12)
    layout.setVerticalSpacing(INPUTS_LAYOUT_VSPACING)


def _pop_reusable_widget(
    attr_def: AbstractAttrDef,
    widgets: List[BaseAttrDefWidget],
) -> "Union[BaseAttrDefWidget, None]":
    """Pop widget of a value definition that looks the same as 'attr_def'.

    Reused widget keeps its focus, cursor and undo history. The widget gets
    the new attribute definition so it emits the new attribute id.

    Args:
        attr_def (AbstractAttrDef): New attribute definition.
        widgets (List[BaseAttrDefWidget]): Widgets of previous refresh.

    Returns:
        Union[BaseAttrDefWidget, None]: Widget to reuse.

    """
    if not attr_def.is_value_def:
        return None
    attr_def_data = attr_def.serialize()
    for idx, widget in enumerate(widgets):
        if widget.attr_def.serialize() == attr_def_data:
            widget.attr_def = attr_def
            return widgets.pop(idx)
    return None


def _delete_widgets(widgets: List[QtWidgets.QWidget]) -> None:
    for widget in widgets:
        widget.hide()
        widget.deleteLater()


@dataclass
class AttrsSectionInfo:
    """Section of settings.

    Attributes:
        title (str): Section title.
        anchor (Optional[QtWidgets.QWidget]): Header widget of the section.
        enabled (Optional[bool]): Optional plugin of the section is
            enabled, 'None' when it differs between selected items.

    """
    title: str
    anchor: QtWidgets.QWidget | None = None
    enabled: bool | None = True


class _SectionHeader(QtWidgets.QWidget):
    """Section title with an optional toggle of the plugin before it."""
    def __init__(
        self, title: str, top_space: int, parent: QtWidgets.QWidget
    ) -> None:
        super().__init__(parent)
        title_label = AYLabel(title, parent=self, bold=True)
        # Same height and spacing as titles of sections around
        self.setContentsMargins(0, top_space, 0, 0)
        self.setMinimumHeight(SECTION_TITLE_HEIGHT + top_space)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(title_label, 0)
        layout.addStretch(1)

    def set_toggle_widget(self, widget: QtWidgets.QWidget) -> None:
        self.layout().insertWidget(0, widget, 0)
        widget.setVisible(True)


def _get_title_text(label: str) -> str:
    """Plain text of label that may contain html tags."""
    return html.unescape(re.sub(r"<[^>]+>", "", label)).strip()


def _is_active_def(attr_def: AbstractAttrDef) -> bool:
    """Toggle of optional publish plugin."""
    return isinstance(attr_def, BoolDef) and attr_def.key == "active"


def _set_plugin_widgets_enabled(
    widgets: list[QtWidgets.QWidget], enabled: bool
) -> None:
    """Options of disabled plugin are not used."""
    for widget in widgets:
        if isinstance(widget, BaseAttrDefWidget):
            widget.setEnabled(enabled and widget.attr_def.enabled)
        else:
            widget.setEnabled(enabled)


@dataclass
class _PluginSectionDefs:
    """Definitions of a publish plugin in one section.

    Attributes:
        plugin_attr_defs (PublishAttrDefsInfo): Definitions of the plugin.
        attr_defs (list[AbstractAttrDef]): Definitions in the section.
        skip_ids (set[str]): Ids of definitions not shown as rows.
        active_id (Optional[str]): Id of the optional toggle of the plugin.
        has_options (bool): There are options other than the toggle.

    """
    plugin_attr_defs: PublishAttrDefsInfo
    attr_defs: list[AbstractAttrDef] = field(default_factory=list)
    skip_ids: set[str] = field(default_factory=set)
    active_id: str | None = None
    has_options: bool = False

    def prepare(self) -> None:
        """Find the toggle and skip definitions not needed under a title.

        Leading and trailing separators are replaced by the section spacing.
        Labels and separators without any options are not shown.
        """
        visible_defs = [
            attr_def
            for attr_def in self.attr_defs
            if attr_def.visible and not isinstance(attr_def, UnknownDef)
        ]
        for attr_def in visible_defs:
            if _is_active_def(attr_def):
                self.active_id = attr_def.id
                visible_defs.remove(attr_def)
                break

        self.has_options = any(
            attr_def.is_value_def or isinstance(attr_def, ButtonDef)
            for attr_def in visible_defs
        )
        if not self.has_options:
            self.skip_ids.update(attr_def.id for attr_def in visible_defs)
            return
        while visible_defs and isinstance(visible_defs[0], UISeparatorDef):
            self.skip_ids.add(visible_defs.pop(0).id)
        while visible_defs and isinstance(visible_defs[-1], UISeparatorDef):
            self.skip_ids.add(visible_defs.pop(-1).id)


def _get_publish_sections(
    result: list[PublishAttrDefsInfo],
) -> list[tuple[str, list[_PluginSectionDefs]]]:
    """Publish plugin definitions grouped by section.

    Section of a definition is its 'section', otherwise the section label of
    its plugin. Sections are in the order they first appear. Sections with
    only the optional toggle of one plugin are listed together in the last
    section. Sections with nothing to show have no title.

    """
    defs_by_section: dict[str, list[_PluginSectionDefs]] = {}
    for plugin_attr_defs in result:
        items_by_section = {}
        for attr_def in plugin_attr_defs.attr_defs:
            title = attr_def.section or plugin_attr_defs.section_label
            item = items_by_section.get(title)
            if item is None:
                item = _PluginSectionDefs(plugin_attr_defs)
                items_by_section[title] = item
                defs_by_section.setdefault(title, []).append(item)
            item.attr_defs.append(attr_def)
        for item in items_by_section.values():
            item.prepare()

    sections = []
    optional_items = []
    for title, items in defs_by_section.items():
        if not any(item.has_options for item in items):
            toggles_count = sum(item.active_id is not None for item in items)
            if toggles_count == 1:
                optional_items.extend(items)
                continue
            if toggles_count == 0:
                title = ""
        sections.append((title, items))
    if optional_items:
        sections.append((OPTIONAL_PLUGINS_TITLE, optional_items))
    return sections


def align_attr_label(label_widget: QtWidgets.QLabel) -> None:
    """Dim left aligned label with the same row height for all inputs."""
    label_widget.setAlignment(
        QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
    )
    label_widget.setMinimumHeight(ATTR_ROW_HEIGHT)
    set_style_property(label_widget, "dim", "1")


class _CreateAttrDefInfo:
    """Helper class to store information about create attribute definition."""
    def __init__(
        self,
        attr_def: AbstractAttrDef,
        instance_ids: List["Union[str, None]"],
        defaults: List[Any],
        label_widget: "Union[AttributeDefinitionsLabel, None]",
    ):
        self.attr_def: AbstractAttrDef = attr_def
        self.instance_ids: List["Union[str, None]"] = instance_ids
        self.defaults: List[Any] = defaults
        self.label_widget: "Union[AttributeDefinitionsLabel, None]" = (
            label_widget
        )


class _PublishAttrDefInfo:
    """Helper class to store information about publish attribute definition."""
    def __init__(
        self,
        attr_def: AbstractAttrDef,
        plugin_name: str,
        instance_ids: List["Union[str, None]"],
        defaults: List[Any],
        label_widget: "Union[AttributeDefinitionsLabel, None]",
    ):
        self.attr_def: AbstractAttrDef = attr_def
        self.plugin_name: str = plugin_name
        self.instance_ids: List["Union[str, None]"] = instance_ids
        self.defaults: List[Any] = defaults
        self.label_widget: "Union[AttributeDefinitionsLabel, None]" = (
            label_widget
        )
        # Option widgets of plugin turned on/off by this value and section
        #   with this value in the title
        self.plugin_widgets: list[QtWidgets.QWidget] = []
        self.plugin_section: AttrsSectionInfo | None = None


class _BaseAttrsWidget(QtWidgets.QWidget):
    """Grid of attribute definitions that can be filtered.

    Rows are filtered by label (or key) of attribute definition. Label and
    separator definitions are hidden while filter is active.
    """
    empty_text = "Nothing to set"
    content_changed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget):
        super().__init__(parent)

        content_widget = QtWidgets.QWidget(self)
        empty_label = AYLabel(self.empty_text, parent=content_widget, dim=True)
        empty_label.setVisible(False)

        attr_def_widget = QtWidgets.QWidget(content_widget)
        attr_def_layout = QtWidgets.QGridLayout(attr_def_widget)
        setup_attr_grid_layout(attr_def_layout)

        content_layout = QtWidgets.QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(empty_label, 0)
        content_layout.addWidget(attr_def_widget, 0)
        content_layout.addStretch(1)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(content_widget)

        self._filter_text = ""
        self._filter_rows: list[tuple[
            str, list[QtWidgets.QWidget], QtWidgets.QLabel | None, str
        ]] = []
        self._filter_decorations: list[QtWidgets.QWidget] = []
        # Section header with range of its rows in '_filter_rows'
        self._filter_headers: list[tuple[QtWidgets.QWidget, int, int]] = []

        self._content_widget = content_widget
        self._empty_label = empty_label
        self._attr_def_widget = attr_def_widget
        self._attr_def_layout = attr_def_layout
        self._attr_def_widgets: list[BaseAttrDefWidget] = []
        self._label_widgets: list[AttributeDefinitionsLabel] = []
        self._section_infos: list[AttrsSectionInfo] = []

    def get_sections(self) -> list[AttrsSectionInfo]:
        """Sections of settings.

        Sections with all rows hidden by filter are skipped.
        """
        return [
            section
            for section in self._section_infos
            if section.anchor is None or not section.anchor.isHidden()
        ]

    def set_instances_valid(self, valid):
        """Change valid state of current instances."""
        if self._content_widget.isEnabled() != valid:
            self._content_widget.setEnabled(valid)

    def set_filter_text(self, text: str) -> None:
        """Show only attributes with label containing the text."""
        self._filter_text = text
        self._apply_filter()

    def has_content(self) -> bool:
        """There are attribute definitions to show."""
        return bool(self._filter_rows or self._filter_decorations)

    def get_label_column_width(self) -> int:
        """Width of the widest label next to its input.

        Labels hidden by filter are included so the width does not change
            with the filter.
        """
        layout = self._attr_def_layout
        width = 0
        for idx in range(layout.count()):
            _row, col, _row_span, col_span = layout.getItemPosition(idx)
            widget = layout.itemAt(idx).widget()
            if col == 0 and col_span == 1 and widget is not None:
                width = max(width, widget.sizeHint().width())
        return width

    def set_label_column_width(self, width: int) -> None:
        """Align inputs with inputs of other attributes widget."""
        self._attr_def_layout.setColumnMinimumWidth(
            0, max(ATTR_LABEL_COLUMN_WIDTH, width)
        )

    def _clear_content(self) -> list[BaseAttrDefWidget]:
        """Empty the grid and return attribute widgets for reuse.

        Widgets that are not reused are deleted by '_finish_content'.
        """
        layout = self._attr_def_layout
        while layout.count():
            layout.takeAt(0)
        # Toggles in section headers would be deleted with the header
        for widget in self._attr_def_widgets:
            if widget.parent() is not self._attr_def_widget:
                widget.setParent(self._attr_def_widget)
        _delete_widgets(self._label_widgets)
        self._label_widgets = []
        self._filter_rows = []
        self._filter_decorations = []
        self._filter_headers = []
        self._section_infos = []
        prev_widgets = self._attr_def_widgets
        self._attr_def_widgets = []
        return prev_widgets

    def _create_section_header(
        self, title: str, row: int
    ) -> _SectionHeader:
        top_space = 16 if row else 0
        header = _SectionHeader(title, top_space, self._attr_def_widget)
        self._attr_def_layout.addWidget(header, row, 0, 1, 2)
        self._label_widgets.append(header)
        return header

    def _get_attr_def_widget(
        self,
        attr_def: AbstractAttrDef,
        prev_widgets: list[BaseAttrDefWidget],
    ) -> BaseAttrDefWidget:
        widget = _pop_reusable_widget(attr_def, prev_widgets)
        if widget is None:
            widget = create_widget_for_attr_def(
                attr_def,
                self._attr_def_widget,
                handle_revert_to_default=False,
            )
            widget.value_changed.connect(self._input_value_changed)
            widget.revert_to_default_requested.connect(
                self._on_request_revert_to_default
            )
        else:
            # Toggle of plugin may have disabled the widget
            widget.setEnabled(attr_def.enabled)
        self._attr_def_widgets.append(widget)
        return widget

    def _create_label_widget(
        self, attr_def: AbstractAttrDef, label: str
    ) -> AttributeDefinitionsLabel:
        label_widget = AttributeDefinitionsLabel(
            attr_def.id, label, self._attr_def_widget
        )
        label_widget.revert_to_default_requested.connect(
            self._on_request_revert_to_default
        )
        tooltip = attr_def.tooltip
        if tooltip:
            label_widget.setToolTip(tooltip)
        align_attr_label(label_widget)
        self._label_widgets.append(label_widget)
        return label_widget

    def _finish_content(self, prev_widgets: list[BaseAttrDefWidget]) -> None:
        _delete_widgets(prev_widgets)
        self._apply_filter()
        self.content_changed.emit()

    def _input_value_changed(self, value, attr_id):
        raise NotImplementedError

    def _on_request_revert_to_default(self, attr_id):
        raise NotImplementedError

    def _add_filter_row(
        self,
        attr_def: AbstractAttrDef,
        widgets: list[QtWidgets.QWidget],
        label_widget: QtWidgets.QLabel | None = None,
    ) -> None:
        if not attr_def.is_value_def and not isinstance(attr_def, ButtonDef):
            if (
                isinstance(attr_def, UISeparatorDef)
                and not self._filter_rows
                and not self._filter_decorations
            ):
                # Column title already separates the first group
                for widget in widgets:
                    widget.setVisible(False)
                return
            self._filter_decorations.extend(widgets)
            return
        label = attr_def.label or ""
        search_text = (label or attr_def.key or "").lower()
        self._filter_rows.append((search_text, widgets, label_widget, label))

    def _apply_filter(self) -> None:
        filter_text = self._filter_text.strip().lower()
        any_visible = False
        for search_text, widgets, label_widget, label in self._filter_rows:
            visible = filter_text in search_text
            any_visible = any_visible or visible
            for widget in widgets:
                widget.setVisible(visible)
            if label_widget is not None:
                self._set_label_highlight(label_widget, label, filter_text)

        for widget in self._filter_decorations:
            widget.setVisible(not filter_text)

        for header, start, end in self._filter_headers:
            header.setVisible(not filter_text or any(
                filter_text in search_text
                for search_text, *_ in self._filter_rows[start:end]
            ))

        if not filter_text and self._filter_decorations:
            any_visible = True

        empty_text = self.empty_text
        if filter_text and self._filter_rows:
            empty_text = "No options match the filter"
        self._empty_label.setText(empty_text)
        self._empty_label.setVisible(not any_visible)

    def _set_label_highlight(
        self,
        label_widget: QtWidgets.QLabel,
        label: str,
        filter_text: str,
    ) -> None:
        lower_label = label.lower()
        start = lower_label.find(filter_text) if filter_text else -1
        if start < 0 or len(lower_label) != len(label):
            label_widget.setTextFormat(QtCore.Qt.AutoText)
            label_widget.setText(label)
            return
        end = start + len(filter_text)
        color = get_ayon_style().model.palette()[
            "--md-sys-color-primary-dark"
        ]
        label_widget.setTextFormat(QtCore.Qt.RichText)
        label_widget.setText(
            f"{html.escape(label[:start])}"
            f"<span style=\"color: {color}; font-weight: bold;\">"
            f"{html.escape(label[start:end])}</span>"
            f"{html.escape(label[end:])}"
        )


class CreatorAttrsWidget(_BaseAttrsWidget):
    """Widget showing creator specific attributes for selected instances.

    Attributes are defined on creator so are dynamic. Their look and type is
    based on attribute definitions that are defined in
    `~/ayon_core/lib/attribute_definitions.py` and their widget
    representation in `~/ayon_core/tools/attribute_defs/*`.

    Widgets are disabled if context of instance is not valid.

    Definitions are shown for all instance no matter if they are created with
    different creators. If creator have same (similar) definitions their
    widgets are merged into one (different label does not count).
    """
    empty_text = "No product settings"

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        controller.register_event_callback(
            "create.context.create.attrs.changed",
            self._on_instance_attr_defs_change
        )
        controller.register_event_callback(
            "create.context.value.changed",
            self._on_instance_value_change
        )

        self._controller: AbstractPublisherFrontend = controller

        self._attr_def_info_by_id: Dict[str, _CreateAttrDefInfo] = {}
        self._current_instance_ids = set()

    def set_current_instances(self, instance_ids):
        """Set current instances for which are attribute definitions shown."""

        self._current_instance_ids = set(instance_ids)
        self._refresh_content()

    def _refresh_content(self):
        prev_widgets = self._clear_content()
        self._attr_def_info_by_id = {}

        result = self._controller.get_creator_attribute_definitions(
            self._current_instance_ids
        )

        content_layout = self._attr_def_layout
        self._section_infos.append(AttrsSectionInfo("Product settings"))

        # Definitions without a section are under the column title
        items_by_section = {None: []}
        for attr_def, info_by_id in result:
            items_by_section.setdefault(
                attr_def.section or None, []
            ).append((attr_def, info_by_id))

        row = 0
        for title, items in items_by_section.items():
            header = None
            if title and any(attr_def.visible for attr_def, _ in items):
                header = self._create_section_header(title, row)
                self._section_infos.append(AttrsSectionInfo(title, header))
                row += 1
            first_row = len(self._filter_rows)
            prev_def = None
            for attr_def, info_by_id in items:
                if isinstance(attr_def, ButtonDef):
                    inner_callback = CreateButtonCallback(
                        self._controller,
                        attr_def.key,
                        list(info_by_id),
                    )
                    attr_def = attr_def.clone()
                    attr_def.set_callback(inner_callback)

                widget = self._get_attr_def_widget(attr_def, prev_widgets)
                default_values = []
                if attr_def.is_value_def:
                    values = []
                    for item in info_by_id.values():
                        values.append(item["value"])
                        # 'set' cannot be used for default values because
                        #    they can be unhashable types, e.g. 'list'.
                        default = item["default"]
                        if default not in default_values:
                            default_values.append(default)

                    if len(values) == 1:
                        value = values[0]
                        if value is not None:
                            widget.set_value(values[0])
                    else:
                        widget.set_value(values, True)

                attr_def_info = _CreateAttrDefInfo(
                    attr_def, list(info_by_id), default_values, None
                )
                self._attr_def_info_by_id[attr_def.id] = attr_def_info

                if not attr_def.visible:
                    continue

                col_num = 0
                if attr_def.is_label_horizontal and (
                    attr_def.is_value_def
                    or isinstance(attr_def, ButtonDef)
                ):
                    col_num = 1

                expand_cols = 2 - col_num

                is_overriden = False
                label = attr_def.label
                if isinstance(attr_def, UILabelDef):
                    label = None
                    # Label after a separator is a title of group of settings
                    if isinstance(prev_def, UISeparatorDef):
                        self._section_infos.append(AttrsSectionInfo(
                            _get_title_text(attr_def.label), widget
                        ))

                elif attr_def.is_value_def:
                    is_overriden = any(
                        item["value"] != item["default"]
                        for item in info_by_id.values()
                    )
                prev_def = attr_def

                row_widgets = [widget]
                if label:
                    label_widget = self._create_label_widget(attr_def, label)
                    row_widgets.append(label_widget)
                    content_layout.addWidget(
                        label_widget, row, 0, 1, expand_cols
                    )
                    if not attr_def.is_label_horizontal:
                        row += 1
                    attr_def_info.label_widget = label_widget
                    label_widget.set_overridden(is_overriden)

                content_layout.addWidget(
                    widget, row, col_num, 1, expand_cols
                )
                self._add_filter_row(
                    attr_def, row_widgets, attr_def_info.label_widget
                )
                row += 1

            if header is not None:
                self._filter_headers.append(
                    (header, first_row, len(self._filter_rows))
                )

        self._finish_content(prev_widgets)

    def _on_instance_attr_defs_change(self, event):
        for instance_id in event.data["instance_ids"]:
            if instance_id in self._current_instance_ids:
                self._refresh_content()
                break

    def _on_instance_value_change(self, event):
        # TODO try to find more optimized way to update values instead of
        #     force refresh of all of them.
        for instance_id, changes in event["instance_changes"].items():
            if (
                instance_id in self._current_instance_ids
                and "creator_attributes" in changes
            ):
                self._refresh_content()
                break

    def _input_value_changed(self, value, attr_id):
        attr_def_info = self._attr_def_info_by_id.get(attr_id)
        if attr_def_info is None:
            return

        if attr_def_info.label_widget is not None:
            defaults = attr_def_info.defaults
            is_overriden = len(defaults) != 1 or value not in defaults
            attr_def_info.label_widget.set_overridden(is_overriden)

        self._controller.set_instances_create_attr_values(
            attr_def_info.instance_ids,
            attr_def_info.attr_def.key,
            value
        )

    def _on_request_revert_to_default(self, attr_id):
        attr_def_info = self._attr_def_info_by_id.get(attr_id)
        if attr_def_info is None:
            return
        self._controller.revert_instances_create_attr_values(
            attr_def_info.instance_ids,
            attr_def_info.attr_def.key,
        )
        self._refresh_content()


class PublishPluginAttrsWidget(_BaseAttrsWidget):
    """Widget showing publish plugin attributes for selected instances.

    Attributes are defined on publish plugins. Publish plugin may define
    attribute definitions but must inherit `AYONPyblishPluginMixin`
    (~/ayon_core/pipeline/publish). At the moment requires to implement
    `get_attribute_defs` and `convert_attribute_values` class methods.

    Look and type of attributes is based on attribute definitions that are
    defined in `~/ayon_core/lib/attribute_definitions.py` and their
    widget representation in `~/ayon_core/tools/attribute_defs/*`.

    Widgets are disabled if context of instance is not valid.

    Definitions are shown for all instance no matter if they have different
    product base types. Similar definitions are merged into one (different
    label does not count).
    """
    empty_text = "No publish settings"
    sections_changed = QtCore.Signal()

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        controller.register_event_callback(
            "create.context.publish.attrs.changed",
            self._on_instance_attr_defs_change
        )
        controller.register_event_callback(
            "create.context.value.changed",
            self._on_instance_value_change
        )

        self._current_instance_ids = set()
        self._context_selected = False

        self._controller: AbstractPublisherFrontend = controller

        self._attr_def_info_by_id: Dict[str, _PublishAttrDefInfo] = {}

    def set_current_instances(self, instance_ids, context_selected):
        """Set current instances for which are attribute definitions shown."""

        self._current_instance_ids = set(instance_ids)
        self._context_selected = context_selected
        self._refresh_content()

    def _refresh_content(self):
        prev_widgets = self._clear_content()
        self._attr_def_info_by_id = {}

        result = self._controller.get_publish_attribute_definitions(
            self._current_instance_ids, self._context_selected
        )

        # Option widgets of plugins, toggles of plugins and their state
        widgets_by_plugin: dict[str, list[QtWidgets.QWidget]] = {}
        toggles: list[tuple[_PublishAttrDefInfo, bool]] = []
        row = 0
        for title, items in _get_publish_sections(result):
            section = AttrsSectionInfo(title)
            # Toggle of the only plugin in the section is in the title
            title_active_id = None
            if len(items) == 1 and items[0].has_options:
                title_active_id = items[0].active_id
            if title:
                section.anchor = self._create_section_header(title, row)
                self._section_infos.append(section)
                row += 1
            first_row = len(self._filter_rows)
            for item in items:
                row = self._add_plugin_rows(
                    item,
                    title_active_id,
                    row,
                    prev_widgets,
                    section,
                    widgets_by_plugin,
                    toggles,
                )
            if section.anchor is not None:
                self._filter_headers.append(
                    (section.anchor, first_row, len(self._filter_rows))
                )

        for attr_def_info, enabled in toggles:
            attr_def_info.plugin_widgets = widgets_by_plugin[
                attr_def_info.plugin_name
            ]
            _set_plugin_widgets_enabled(attr_def_info.plugin_widgets, enabled)

        self._finish_content(prev_widgets)

    def _add_plugin_rows(
        self,
        item: _PluginSectionDefs,
        title_active_id: str | None,
        row: int,
        prev_widgets: list[BaseAttrDefWidget],
        section: AttrsSectionInfo,
        widgets_by_plugin: dict[str, list[QtWidgets.QWidget]],
        toggles: list[tuple[_PublishAttrDefInfo, bool]],
    ) -> int:
        attr_def_layout = self._attr_def_layout
        plugin_attr_defs = item.plugin_attr_defs
        plugin_widgets = widgets_by_plugin.setdefault(
            plugin_attr_defs.plugin_name, []
        )
        for attr_def in item.attr_defs:
            values = []
            default_values = []
            is_overriden = False
            for (instance_id, value, default_value) in (
                plugin_attr_defs.values.get(attr_def.key, [])
            ):
                values.append(value)
                if not is_overriden and value != default_value:
                    is_overriden = True
                # 'set' cannot be used for default values because they can
                #    be unhashable types, e.g. 'list'.
                if default_value not in default_values:
                    default_values.append(default_value)

            if isinstance(attr_def, ButtonDef):
                inner_callback = PublishButtonCallback(
                    self._controller,
                    attr_def.key,
                    plugin_attr_defs.plugin_name,
                    list(plugin_attr_defs.instance_ids),
                )
                attr_def = attr_def.clone()
                attr_def.set_callback(inner_callback)

            widget = self._get_attr_def_widget(attr_def, prev_widgets)
            visible_widget = attr_def.visible
            # Hide unknown values of publish plugins
            # - The keys in most of the cases does not represent what
            #    would label represent
            if (
                isinstance(attr_def, UnknownDef)
                or attr_def.id in item.skip_ids
                or attr_def.id == title_active_id
            ):
                widget.setVisible(False)
                visible_widget = False

            label_widget = None
            if visible_widget:
                col_num = 0
                if attr_def.is_label_horizontal and (
                    attr_def.is_value_def
                    or isinstance(attr_def, ButtonDef)
                ):
                    col_num = 1

                expand_cols = 2 - col_num

                label = attr_def.label
                if isinstance(attr_def, UILabelDef):
                    label = None

                row_widgets = [widget]
                if label:
                    label_widget = self._create_label_widget(
                        attr_def, label
                    )
                    row_widgets.append(label_widget)
                    attr_def_layout.addWidget(
                        label_widget, row, 0, 1, expand_cols
                    )
                    if not attr_def.is_label_horizontal:
                        row += 1
                attr_def_layout.addWidget(
                    widget, row, col_num, 1, expand_cols
                )
                self._add_filter_row(attr_def, row_widgets, label_widget)
                if attr_def.id != item.active_id:
                    plugin_widgets.extend(row_widgets)
                row += 1

            if not attr_def.is_value_def:
                continue

            multivalue = len(values) > 1

            attr_def_info = _PublishAttrDefInfo(
                attr_def,
                plugin_attr_defs.plugin_name,
                plugin_attr_defs.instance_ids,
                default_values,
                label_widget,
            )
            self._attr_def_info_by_id[attr_def.id] = attr_def_info

            if attr_def.id == item.active_id:
                toggles.append((attr_def_info, any(values)))

            if attr_def.id == title_active_id:
                section.anchor.set_toggle_widget(widget)
                plugin_label = attr_def.label or plugin_attr_defs.plugin_name
                widget.setToolTip(
                    attr_def.tooltip or f"Run '{plugin_label}'"
                )
                if all(values):
                    section.enabled = True
                elif not any(values):
                    section.enabled = False
                else:
                    section.enabled = None
                attr_def_info.plugin_section = section

            if multivalue:
                widget.set_value(values, multivalue)
            else:
                widget.set_value(values[0])

            if label_widget is not None:
                label_widget.set_overridden(is_overriden)
        return row

    def _input_value_changed(self, value, attr_id):
        attr_def_info = self._attr_def_info_by_id.get(attr_id)
        if attr_def_info is None:
            return

        if attr_def_info.label_widget is not None:
            defaults = attr_def_info.defaults
            is_overriden = len(defaults) != 1 or value not in defaults
            attr_def_info.label_widget.set_overridden(is_overriden)

        self._controller.set_instances_publish_attr_values(
            attr_def_info.instance_ids,
            attr_def_info.plugin_name,
            attr_def_info.attr_def.key,
            value
        )
        # Changes made in UI are not emitted back as value changes
        _set_plugin_widgets_enabled(attr_def_info.plugin_widgets, bool(value))
        section = attr_def_info.plugin_section
        if section is not None:
            section.enabled = bool(value)
            self.sections_changed.emit()

    def _on_request_revert_to_default(self, attr_id):
        attr_def_info = self._attr_def_info_by_id.get(attr_id)
        if attr_def_info is None:
            return

        self._controller.revert_instances_publish_attr_values(
            attr_def_info.instance_ids,
            attr_def_info.plugin_name,
            attr_def_info.attr_def.key,
        )
        self._refresh_content()

    def _on_instance_attr_defs_change(self, event):
        for instance_id in event.data:
            if (
                instance_id is None and self._context_selected
                or instance_id in self._current_instance_ids
            ):
                self._refresh_content()
                break

    def _on_instance_value_change(self, event):
        # TODO try to find more optimized way to update values instead of
        #     force refresh of all of them.
        for instance_id, changes in event["instance_changes"].items():
            if (
                instance_id in self._current_instance_ids
                and "publish_attributes" in changes
            ):
                self._refresh_content()
                break
