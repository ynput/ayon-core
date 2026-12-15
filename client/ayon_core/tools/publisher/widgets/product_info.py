from __future__ import annotations

import os
import uuid
import shutil

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.style import get_objected_colors
from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.ui.components import (
    AYButton,
    AYContainer,
    AYLabel,
)
from ayon_core.ui.style_types import get_ayon_style

from .thumbnail_widget import IDENTITY_THUMBNAIL_SIZE, ThumbnailWidget
from .widgets import ExpandingFilterWidget, SectionWidget
from .product_context import GlobalAttrsWidget
from .product_attributes import (
    AttrsSectionInfo,
    CreatorAttrsWidget,
    PublishPluginAttrsWidget,
)


class SettingsOutlineWidget(QtWidgets.QWidget):
    """Dimmed list of settings sections, a click scrolls to the section.

    Each entry shows a summary of the section: a dot before the title when
    settings were changed from defaults, a ring when values differ between
    selected items and a badge with state of optional plugins after it.
    """
    entry_clicked = QtCore.Signal(int)

    entry_height = 24
    marker_size = 6
    text_offset = 20

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed
        )
        palette = get_ayon_style().model.palette()
        self._text_color = QtGui.QColor(
            palette["--md-ref-palette-neutral-variant50"]
        )
        self._hover_color = QtGui.QColor(
            palette["--md-sys-color-on-surface-variant-dark"]
        )
        self._current_color = QtGui.QColor(
            palette["--md-sys-color-on-surface-dark"]
        )
        self._marker_color = QtGui.QColor(
            palette["--md-sys-color-primary-dark"]
        )
        self._rail_color = QtGui.QColor(
            palette["--md-sys-color-surface-container-high-dark"]
        )
        self._changed_color = get_objected_colors(
            "font-overridden"
        ).get_qcolor()
        self._entries: list[AttrsSectionInfo] = []
        self._current_idx = -1
        self._hover_idx = -1

    def set_entries(self, entries: list[AttrsSectionInfo]) -> None:
        self._entries = list(entries)
        self._current_idx = min(self._current_idx, len(self._entries) - 1)
        self._hover_idx = -1
        self.updateGeometry()
        self.update()

    def set_current_index(self, idx: int) -> None:
        if idx != self._current_idx:
            self._current_idx = idx
            self.update()

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(160, len(self._entries) * self.entry_height)

    def minimumSizeHint(self) -> QtCore.QSize:
        return self.sizeHint()

    def event(self, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.ToolTip:
            idx = self._index_at(event.pos())
            if idx < 0:
                QtWidgets.QToolTip.hideText()
            else:
                QtWidgets.QToolTip.showText(
                    event.globalPos(), self._get_tooltip(idx), self
                )
            return True
        return super().event(event)

    def _get_tooltip(self, idx: int) -> str:
        entry = self._entries[idx]
        lines = [f"<b>{entry.title}</b>"]
        if entry.toggles:
            lines.append(
                f"{entry.toggles_on} of {entry.toggles} optional"
                " plug-ins are on"
            )
        if entry.enabled is False:
            lines.append("Plug-in is off")
        elif entry.enabled is None:
            lines.append("Plug-in is off for some of the selected items")
        if entry.changed:
            noun = "setting" if entry.changed == 1 else "settings"
            lines.append(f"{entry.changed} {noun} changed from default")
        if entry.differs:
            noun = "settings differ"
            if entry.differs == 1:
                noun = "setting differs"
            lines.append(
                f"{entry.differs} {noun} between the selected items"
            )
        return "<br>".join(lines)

    @staticmethod
    def _get_badge(entry: AttrsSectionInfo) -> str:
        if entry.toggles:
            return f"{entry.toggles_on}/{entry.toggles}"
        if entry.enabled is False:
            return "off"
        if entry.enabled is None:
            return "mixed"
        return ""

    def _index_at(self, pos: QtCore.QPoint) -> int:
        idx = pos.y() // self.entry_height
        if 0 <= idx < len(self._entries):
            return idx
        return -1

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        idx = self._index_at(event.pos())
        if idx != self._hover_idx:
            self._hover_idx = idx
            cursor = QtCore.Qt.ArrowCursor
            if idx >= 0:
                cursor = QtCore.Qt.PointingHandCursor
            self.setCursor(cursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.LeftButton:
            idx = self._index_at(event.pos())
            if idx >= 0:
                self.entry_clicked.emit(idx)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        height = len(self._entries) * self.entry_height
        painter.fillRect(QtCore.QRect(0, 0, 1, height), self._rail_color)
        metrics = self.fontMetrics()
        size = self.marker_size
        for idx, entry in enumerate(self._entries):
            rect = QtCore.QRect(
                0, idx * self.entry_height, self.width(), self.entry_height
            )
            color = self._text_color
            if idx == self._current_idx:
                color = self._current_color
                painter.fillRect(
                    QtCore.QRect(0, rect.top() + 4, 2, rect.height() - 8),
                    self._marker_color,
                )
            elif idx == self._hover_idx:
                color = self._hover_color

            right = rect.right() - 4
            badge = self._get_badge(entry)
            if badge:
                badge_width = metrics.horizontalAdvance(badge)
                painter.setPen(self._text_color)
                painter.drawText(
                    QtCore.QRect(
                        right - badge_width, rect.top(),
                        badge_width, rect.height()
                    ),
                    QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                    badge,
                )
                right -= badge_width + 8

            # Changed values fill the marker, differing values ring it
            center = QtCore.QPointF(
                self.text_offset / 2 + 1, rect.center().y() + 1
            )
            if entry.differs:
                painter.setPen(QtGui.QPen(self._hover_color, 1.2))
                painter.setBrush(QtCore.Qt.NoBrush)
                painter.drawEllipse(center, size / 2 + 1, size / 2 + 1)
            if entry.changed:
                radius = size / 2
                if entry.differs:
                    radius -= 1.5
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(self._changed_color)
                painter.drawEllipse(center, radius, radius)

            if entry.enabled is False:
                color = QtGui.QColor(color)
                color.setAlphaF(0.55)
            text_rect = QtCore.QRect(
                self.text_offset, rect.top(),
                max(0, right - self.text_offset), rect.height()
            )
            painter.setPen(color)
            painter.drawText(
                text_rect,
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                metrics.elidedText(
                    entry.title, QtCore.Qt.ElideRight, text_rect.width()
                ),
            )
        painter.end()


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
        thumbnail_widget.setFixedSize(*IDENTITY_THUMBNAIL_SIZE)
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

        # Outline of sections with a summary of their values
        outline_wrap = QtWidgets.QWidget(settings_widget)
        outline_wrap.setFixedWidth(200)
        outline_wrap.setVisible(False)
        outline_widget = SettingsOutlineWidget(outline_wrap)
        outline_layout = QtWidgets.QVBoxLayout(outline_wrap)
        outline_layout.setContentsMargins(0, 3, 0, 0)
        outline_layout.setSpacing(0)
        outline_layout.addWidget(outline_widget, 0)
        outline_layout.addStretch(1)

        attrs_row = QtWidgets.QWidget(settings_widget)
        attrs_row_layout = QtWidgets.QHBoxLayout(attrs_row)
        attrs_row_layout.setContentsMargins(0, 0, 0, 0)
        attrs_row_layout.setSpacing(16)
        attrs_row_layout.addWidget(outline_wrap, 0)
        attrs_row_layout.addWidget(attrs_scroll, 1)

        outline_anim = QtCore.QPropertyAnimation(
            attrs_scroll.verticalScrollBar(), b"value", self
        )
        outline_anim.setDuration(180)
        outline_anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)

        no_settings_label = AYLabel(parent=settings_widget, dim=True)
        no_settings_label.setAlignment(QtCore.Qt.AlignCenter)
        no_settings_label.setWordWrap(True)
        no_settings_label.setVisible(False)

        settings_widget.add_widget(convert_widget, 0)
        settings_widget.add_widget(attrs_row, 1)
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
        outline_widget.entry_clicked.connect(self._on_outline_click)
        creator_attrs_widget.sections_changed.connect(outline_widget.update)
        publish_attrs_widget.sections_changed.connect(outline_widget.update)
        scroll_bar = attrs_scroll.verticalScrollBar()
        scroll_bar.valueChanged.connect(self._on_attrs_scroll)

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
        self._attrs_widget = attrs_widget
        self._attrs_row = attrs_row
        self._outline_wrap = outline_wrap
        self._outline_widget = outline_widget
        self._outline_anim = outline_anim
        self._outline_anchors: list[QtWidgets.QWidget] = []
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
        self._attrs_row.setVisible(has_settings)

        # Filter is in the title row of the first visible section
        filter_section = self._publish_widget
        if has_creator:
            filter_section = self._creator_widget
        if filter_section is not self._filter_section:
            self._filter_section.remove_title_widget(self._filter_widget)
            filter_section.add_title_widget(self._filter_widget)
            self._filter_section = filter_section
        self._filter_widget.setVisible(has_settings)
        # Plugin options have their own section titles
        self._publish_widget.set_title_visible(
            filter_section is self._publish_widget
        )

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

        self._refresh_outline()

    def _refresh_outline(self) -> None:
        entries = []
        if not self._creator_widget.isHidden():
            for section in self.creator_attrs_widget.get_sections():
                section.anchor = self._creator_widget
                entries.append(section)
        if not self._publish_widget.isHidden():
            entries.extend(self.publish_attrs_widget.get_sections())
        self._outline_anchors = [section.anchor for section in entries]
        self._outline_widget.set_entries(entries)
        self._outline_wrap.setVisible(len(entries) > 1)
        self._on_attrs_scroll()

    def _get_anchor_y(self, anchor: QtWidgets.QWidget) -> int:
        pos = anchor.mapTo(self._attrs_widget, QtCore.QPoint(0, 0))
        return pos.y() + anchor.contentsMargins().top()

    def _on_attrs_scroll(self, *args) -> None:
        if (
            self._outline_anim.state()
            == QtCore.QAbstractAnimation.Running
        ):
            return
        scroll_bar = self._attrs_scroll.verticalScrollBar()
        value = scroll_bar.value()
        current_idx = 0 if self._outline_anchors else -1
        for idx, anchor in enumerate(self._outline_anchors):
            if self._get_anchor_y(anchor) <= value + 8:
                current_idx = idx

        # Last sections can't reach the top, use the last visible one
        if scroll_bar.maximum() > 0 and value >= scroll_bar.maximum():
            bottom = value + self._attrs_scroll.viewport().height()
            for idx, anchor in enumerate(self._outline_anchors):
                if self._get_anchor_y(anchor) < bottom - anchor.height():
                    current_idx = max(current_idx, idx)
        self._outline_widget.set_current_index(current_idx)

    def _on_outline_click(self, idx: int) -> None:
        scroll_bar = self._attrs_scroll.verticalScrollBar()
        target = min(
            self._get_anchor_y(self._outline_anchors[idx]),
            scroll_bar.maximum(),
        )
        self._outline_anim.stop()
        self._outline_anim.setStartValue(scroll_bar.value())
        self._outline_anim.setEndValue(target)
        self._outline_anim.start()
        self._outline_widget.set_current_index(idx)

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
        self._refresh_outline()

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
