from __future__ import annotations

from typing import Any

from qtpy import QtWidgets, QtCore

from ayon_core.lib import (
    AbstractAttrDef,
    ButtonDef,
    UILabelDef,
    get_attr_defs_visibility,
)
from ayon_core.tools.attribute_defs import (
    BaseAttrDefWidget,
    create_widget_for_attr_def,
)
from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.tools.publisher.constants import (
    INPUTS_LAYOUT_HSPACING,
    INPUTS_LAYOUT_VSPACING,
)

from .utils import PreCreateButtonCallback


class PreCreateWidget(QtWidgets.QWidget):
    def __init__(
        self,
        controller: AbstractPublisherFrontend,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(parent)

        # Precreate attribute defininitions of Creator
        scroll_area = QtWidgets.QScrollArea(self)
        contet_widget = QtWidgets.QWidget(scroll_area)
        scroll_area.setWidget(contet_widget)
        scroll_area.setWidgetResizable(True)

        attributes_widget = AttributesWidget(controller, contet_widget)
        contet_layout = QtWidgets.QVBoxLayout(contet_widget)
        contet_layout.setSpacing(6)
        contet_layout.setContentsMargins(0, 0, 0, 0)
        contet_layout.addWidget(attributes_widget, 0)
        contet_layout.addStretch(1)

        # Widget showed when there are no attribute definitions from creator
        empty_widget = QtWidgets.QWidget(self)
        empty_widget.setVisible(False)

        # Label showed when creator is not selected
        no_creator_label = QtWidgets.QLabel(
            "Creator is not selected",
            empty_widget
        )
        no_creator_label.setWordWrap(True)

        # Creator does not have precreate attributes
        empty_label = QtWidgets.QLabel(
            "This creator has no configurable options",
            empty_widget
        )
        empty_label.setWordWrap(True)
        empty_label.setVisible(False)

        empty_layout = QtWidgets.QVBoxLayout(empty_widget)
        empty_layout.setSpacing(6)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_layout.addWidget(empty_label, 0, QtCore.Qt.AlignCenter)
        empty_layout.addWidget(no_creator_label, 0, QtCore.Qt.AlignCenter)

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(scroll_area, 1)
        main_layout.addWidget(empty_widget, 1)

        controller.register_event_callback(
            "create.context.pre.create.attrs.changed",
            self._pre_create_attr_changed
        )

        self._controller = controller

        self._scroll_area = scroll_area
        self._empty_widget = empty_widget

        self._empty_label = empty_label
        self._no_creator_label = no_creator_label
        self._attributes_widget = attributes_widget
        self._current_identifier = None
        self._attrs_cache = {}

    def reset_cache(self) -> None:
        self._attrs_cache = {}

    def current_value(self):
        return self._attributes_widget.current_value()

    def set_creator_item(self, creator_item):
        creator_selected = False
        identifier = None
        if creator_item is not None:
            creator_selected = True
            identifier = creator_item.identifier

        self._current_identifier = identifier

        attr_defs = self._get_pre_create_attr_defs(identifier)

        self._attributes_widget.set_attr_defs(identifier, attr_defs)

        attr_defs_available = len(attr_defs) > 0
        self._scroll_area.setVisible(attr_defs_available)
        self._empty_widget.setVisible(not attr_defs_available)

        self._empty_label.setVisible(creator_selected)
        self._no_creator_label.setVisible(not creator_selected)

    def _pre_create_attr_changed(self, event):
        identifiers = event["identifiers"]
        for identifier in identifiers:
            self._attrs_cache.pop(identifier, None)

        identifier = self._current_identifier
        if identifier not in identifiers:
            return

        attr_defs = self._get_pre_create_attr_defs(identifier)

        self._attributes_widget.set_attr_defs(identifier, attr_defs)

        attr_defs_available = len(attr_defs) > 0
        self._scroll_area.setVisible(attr_defs_available)
        self._empty_widget.setVisible(not attr_defs_available)

    def _get_pre_create_attr_defs(self, identifier):
        if identifier is None:
            return []

        if identifier in self._attrs_cache:
            return self._attrs_cache[identifier]

        attr_defs = self._controller.get_pre_create_attribute_defs(identifier)
        self._attrs_cache[identifier] = attr_defs
        return attr_defs


class AttributesWidget(QtWidgets.QWidget):
    def __init__(
        self,
        controller: AbstractPublisherFrontend,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(parent)

        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(INPUTS_LAYOUT_HSPACING)
        layout.setVerticalSpacing(INPUTS_LAYOUT_VSPACING)
        layout.setColumnStretch(0, 0)
        layout.setColumnStretch(1, 1)

        self._controller: AbstractPublisherFrontend = controller
        self._layout: QtWidgets.QGridLayout = layout
        self._widgets: list[BaseAttrDefWidget] = []
        self._labels_by_id: dict[str, QtWidgets.QLabel] = {}

    def current_value(self) -> dict[str, Any]:
        output = {}
        for widget in self._widgets:
            attr_def = widget.attr_def
            if attr_def.is_value_def:
                output[attr_def.key] = widget.current_value()
        return output

    def clear_attr_defs(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setVisible(False)
                widget.deleteLater()

        self._widgets = []
        self._labels_by_id = {}

    def set_attr_defs(
        self,
        plugin_id: str | None,
        attr_defs: list[AbstractAttrDef],
    ) -> None:
        self.clear_attr_defs()
        if plugin_id is None:
            return

        row = 0
        for attr_def in attr_defs:
            if isinstance(attr_def, ButtonDef):
                inner_callback = PreCreateButtonCallback(
                    self._controller,
                    attr_def.key,
                    plugin_id,
                )
                attr_def = attr_def.clone()
                attr_def.set_callback(inner_callback)
            widget = create_widget_for_attr_def(attr_def, self)

            expand_cols = 2
            if attr_def.is_label_horizontal and (
                attr_def.is_value_def
                or isinstance(attr_def, ButtonDef)
            ):
                expand_cols = 1

            col_num = 2 - expand_cols

            label = attr_def.label
            if isinstance(attr_def, UILabelDef):
                label = None

            if label:
                label_widget = QtWidgets.QLabel(label, self)
                label_widget.setVisible(attr_def.visible)
                self._labels_by_id[attr_def.id] = label_widget
                tooltip = attr_def.tooltip
                if tooltip:
                    label_widget.setToolTip(tooltip)
                if attr_def.is_label_horizontal:
                    label_widget.setAlignment(
                        QtCore.Qt.AlignRight
                        | QtCore.Qt.AlignVCenter
                    )
                self._layout.addWidget(
                    label_widget, row, 0, 1, expand_cols
                )
                if not attr_def.is_label_horizontal:
                    row += 1

            self._layout.addWidget(
                widget, row, col_num, 1, expand_cols
            )
            self._widgets.append(widget)
            if attr_def.is_value_def:
                widget.value_changed.connect(self._on_value_change)

            row += 1

        self._update_visibility()

    def _on_value_change(self, value: Any, attr_id: str) -> None:
        self._update_visibility()

    def _update_visibility(self) -> None:
        if all(
            widget.attr_def.visibility_condition is None
            for widget in self._widgets
        ):
            return

        widgets_by_id = {
            widget.attr_def.id: widget
            for widget in self._widgets
        }
        visibility_by_id = get_attr_defs_visibility(
            [widget.attr_def for widget in self._widgets],
            self.current_value(),
        )
        for attr_id, visible in visibility_by_id.items():
            widgets_by_id[attr_id].setVisible(visible)
            label_widget = self._labels_by_id.get(attr_id)
            if label_widget is not None:
                label_widget.setVisible(visible)
