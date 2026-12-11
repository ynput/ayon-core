from __future__ import annotations

import os
import uuid
import shutil

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.ui.components import (
    AYButton,
    AYContainer,
    AYLabel,
)

from .thumbnail_widget import ThumbnailWidget
from .widgets import ExpandingFilterWidget, SectionWidget
from .product_context import GlobalAttrsWidget
from .product_attributes import (
    CreatorAttrsWidget,
    PublishPluginAttrsWidget,
)


class ProductInfoWidget(QtWidgets.QWidget):
    """Wrapper widget where attributes of instance/s are modified.
    ┌────────────────────────────────────────────────────────┐
    │ <icon> Product name  [type]                            │
    │ ────────────────────────────────────────────────────── │
    │ ┌───────────┐ Variant   [ input                      ] │  IDENTITY
    │ │ Thumbnail │ Folder    [ folder dialog              ] │
    │ └───────────┘ Task      [ combobox                   ] │
    └────────────────────────────────────────────────────────┘
    ┌────────────────────────────────────────────────────────┐
    │ Product settings                              [filter] │
    │   creator attributes                                   │  SETTINGS
    │ Publish settings                                       │
    │   publish plugin attributes                            │
    └────────────────────────────────────────────────────────┘
    """
    convert_requested = QtCore.Signal()

    thumbnail_width = 150

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)
        self.setObjectName("PublishOptionsWidget")

        # IDENTITY
        identity_widget = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low_Raised,
            layout_margin=16,
        )
        identity_widget.setObjectName("PublisherPanel")

        global_attrs_widget = GlobalAttrsWidget(controller, identity_widget)
        thumbnail_widget = ThumbnailWidget(controller, global_attrs_widget)
        thumbnail_widget.setFixedWidth(self.thumbnail_width)
        thumbnail_widget.setMinimumHeight(self.thumbnail_width * 9 // 16)
        thumbnail_widget.setSizePolicy(
            QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Ignored
        )
        thumbnail_widget.set_buttons_on_hover(True)
        global_attrs_widget.set_thumbnail_widget(thumbnail_widget)

        identity_widget.add_widget(global_attrs_widget, 1)

        # SETTINGS
        settings_widget = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low_Raised,
            layout_spacing=16,
            layout_margin=16,
        )
        settings_widget.setObjectName("PublisherPanel")

        # Legacy products that must be converted before publishing
        convert_widget = QtWidgets.QWidget(settings_widget)
        convert_widget.setVisible(False)

        convert_label = QtWidgets.QLabel(
            (
                "Selection contains products created with an older"
                " publisher. Update them to be able to publish."
            ),
            convert_widget,
        )
        convert_label.setWordWrap(True)

        convert_btn = AYButton(
            "Update products",
            convert_widget,
            variant=AYButton.Variants.Filled,
            icon="update",
        )

        convert_layout = QtWidgets.QHBoxLayout(convert_widget)
        convert_layout.setContentsMargins(0, 0, 0, 0)
        convert_layout.setSpacing(12)
        convert_layout.addWidget(convert_label, 1)
        convert_layout.addWidget(convert_btn, 0)

        attrs_scroll = QtWidgets.QScrollArea(settings_widget)
        attrs_scroll.setWidgetResizable(True)
        attrs_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        attrs_widget = QtWidgets.QWidget(attrs_scroll)

        creator_widget = SectionWidget("Product settings", attrs_widget)
        creator_attrs_widget = CreatorAttrsWidget(
            controller, creator_widget
        )
        creator_widget.set_center_widget(creator_attrs_widget, 0)
        # Filter is in the title row of the first visible section
        filter_widget = ExpandingFilterWidget(
            creator_widget,
            placeholder="Filter settings",
            tooltip="Filter settings (Ctrl+F)",
            expanded_width=180,
            button_variant=AYButton.Variants.Text,
        )
        creator_widget.add_title_widget(filter_widget)

        publish_widget = SectionWidget("Publish settings", attrs_widget)
        publish_attrs_widget = PublishPluginAttrsWidget(
            controller, publish_widget
        )
        publish_widget.set_center_widget(publish_attrs_widget, 0)

        attrs_layout = QtWidgets.QVBoxLayout(attrs_widget)
        attrs_layout.setContentsMargins(0, 0, 8, 0)
        attrs_layout.setSpacing(20)
        attrs_layout.addWidget(creator_widget, 0)
        attrs_layout.addWidget(publish_widget, 0)
        attrs_layout.addStretch(1)
        attrs_scroll.setWidget(attrs_widget)

        no_settings_label = AYLabel(parent=settings_widget, dim=True)
        no_settings_label.setAlignment(QtCore.Qt.AlignCenter)
        no_settings_label.setWordWrap(True)
        no_settings_label.setVisible(False)

        settings_widget.add_widget(convert_widget, 0)
        settings_widget.add_widget(attrs_scroll, 1)
        settings_widget.add_widget(no_settings_label, 1)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(identity_widget, 0)
        layout.addWidget(settings_widget, 1)

        filter_shortcut = QtWidgets.QShortcut(
            QtGui.QKeySequence(QtGui.QKeySequence.Find), self
        )
        filter_shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        filter_shortcut.activated.connect(filter_widget.expand)
        filter_widget.text_changed.connect(self._on_filter_change)

        self._convertor_identifiers = None
        self._current_instances = []
        self._context_selected = False
        self._all_instances_valid = True

        convert_btn.clicked.connect(self._on_convert_click)
        creator_attrs_widget.content_changed.connect(self._update_sections)
        publish_attrs_widget.content_changed.connect(self._update_sections)
        thumbnail_widget.thumbnail_created.connect(self._on_thumbnail_create)
        thumbnail_widget.thumbnail_cleared.connect(self._on_thumbnail_clear)

        controller.register_event_callback(
            "create.model.instances.context.changed",
            self._on_instance_context_change
        )
        controller.register_event_callback(
            "instance.thumbnail.changed",
            self._on_thumbnail_changed
        )

        self._controller: AbstractPublisherFrontend = controller

        self._convert_widget = convert_widget
        self._attrs_scroll = attrs_scroll
        self._creator_widget = creator_widget
        self._publish_widget = publish_widget
        self._filter_section = creator_widget
        self._filter_widget = filter_widget
        self._no_settings_label = no_settings_label

        self.global_attrs_widget = global_attrs_widget

        self.creator_attrs_widget = creator_attrs_widget
        self.publish_attrs_widget = publish_attrs_widget
        self._thumbnail_widget = thumbnail_widget

    def set_current_instances(
        self, instances, context_selected, convertor_identifiers
    ):
        """Change currently selected items.

        Args:
            instances (List[InstanceItem]): List of currently selected
                instances.
            context_selected (bool): Is context selected.
            convertor_identifiers (List[str]): Identifiers of convert items.

        """
        s_convertor_identifiers = set(convertor_identifiers)
        self._current_instances = instances
        self._context_selected = context_selected
        self._convertor_identifiers = s_convertor_identifiers
        self._refresh_instances()

    def _refresh_instances(self):
        instance_ids = {
            instance.id
            for instance in self._current_instances
        }
        context_info_by_id = self._controller.get_instances_context_info(
            instance_ids
        )

        all_valid = True
        for context_info in context_info_by_id.values():
            if not context_info.is_valid:
                all_valid = False
                break

        self._all_instances_valid = all_valid

        self._convert_widget.setVisible(len(self._convertor_identifiers) > 0)
        self.global_attrs_widget.set_current_instances(
            self._current_instances,
            self._context_selected,
            bool(self._convertor_identifiers),
        )
        self.creator_attrs_widget.set_current_instances(instance_ids)
        self.publish_attrs_widget.set_current_instances(
            instance_ids, self._context_selected
        )
        self.creator_attrs_widget.set_instances_valid(all_valid)
        self.publish_attrs_widget.set_instances_valid(all_valid)

        self._update_thumbnails()

    def _update_sections(self) -> None:
        """Show only sections that have settings."""
        has_creator = self.creator_attrs_widget.has_content()
        has_publish = self.publish_attrs_widget.has_content()
        has_settings = has_creator or has_publish
        self._creator_widget.setVisible(has_creator)
        self._publish_widget.setVisible(has_publish)
        self._attrs_scroll.setVisible(has_settings)

        # Filter is in the title row of the first visible section
        filter_section = self._publish_widget
        if has_creator:
            filter_section = self._creator_widget
        if filter_section is not self._filter_section:
            self._filter_section.remove_title_widget(self._filter_widget)
            filter_section.add_title_widget(self._filter_widget)
            self._filter_section = filter_section
        self._filter_widget.setVisible(has_settings)

        if self._current_instances:
            no_settings_text = "Selected products have no settings"
            if len(self._current_instances) == 1:
                no_settings_text = "This product has no settings"
        elif self._context_selected:
            no_settings_text = "Context has no settings"
        else:
            no_settings_text = ""
        self._no_settings_label.setText(no_settings_text)
        self._no_settings_label.setVisible(
            not has_settings and bool(no_settings_text)
        )

        # Inputs of both sections start at the same position
        attrs_widgets = (self.creator_attrs_widget, self.publish_attrs_widget)
        label_width = max(
            widget.get_label_column_width() for widget in attrs_widgets
        )
        for widget in attrs_widgets:
            widget.set_label_column_width(label_width)

    def _on_instance_context_change(self):
        instance_ids = {
            instance.id
            for instance in self._current_instances
        }
        context_info_by_id = self._controller.get_instances_context_info(
            instance_ids
        )
        all_valid = True
        for instance_id, context_info in context_info_by_id.items():
            if not context_info.is_valid:
                all_valid = False
                break

        self._all_instances_valid = all_valid
        self.creator_attrs_widget.set_instances_valid(all_valid)
        self.publish_attrs_widget.set_instances_valid(all_valid)

    def _on_convert_click(self):
        self.convert_requested.emit()

    def _on_filter_change(self, text):
        self.creator_attrs_widget.set_filter_text(text)
        self.publish_attrs_widget.set_filter_text(text)

    def _on_thumbnail_create(self, path):
        instance_ids = [
            instance.id
            for instance in self._current_instances
        ]
        if self._context_selected:
            instance_ids.append(None)

        if not instance_ids:
            return

        mapping = {}
        if len(instance_ids) == 1:
            mapping[instance_ids[0]] = path

        else:
            for instance_id in instance_ids:
                root = os.path.dirname(path)
                ext = os.path.splitext(path)[-1]
                dst_path = os.path.join(root, str(uuid.uuid4()) + ext)
                shutil.copy(path, dst_path)
                mapping[instance_id] = dst_path

        self._controller.set_thumbnail_paths_for_instances(mapping)

    def _on_thumbnail_clear(self):
        instance_ids = [
            instance.id
            for instance in self._current_instances
        ]
        if self._context_selected:
            instance_ids.append(None)

        if not instance_ids:
            return

        mapping = {
            instance_id: None
            for instance_id in instance_ids
        }
        self._controller.set_thumbnail_paths_for_instances(mapping)

    def _on_thumbnail_changed(self, event):
        self._update_thumbnails()

    def _update_thumbnails(self):
        instance_ids = [
            instance.id
            for instance in self._current_instances
        ]
        if self._context_selected:
            instance_ids.append(None)

        if not instance_ids:
            self._thumbnail_widget.setVisible(False)
            self._thumbnail_widget.set_current_thumbnails(None)
            return

        mapping = self._controller.get_thumbnail_paths_for_instances(
            instance_ids
        )
        thumbnail_paths = []
        for instance_id in instance_ids:
            path = mapping[instance_id]
            if path:
                thumbnail_paths.append(path)

        self._thumbnail_widget.setVisible(True)
        self._thumbnail_widget.set_current_thumbnails(thumbnail_paths)
