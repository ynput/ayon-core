"""Simple easy instance view grouping instances into collapsible groups.

View has multiselection ability. Groups are defined by `creator_label`
attribute on instance (Group defined by creator).

Each item can be enabled/disabled with their checkbox, whole group
can be enabled/disabled with checkbox on group or
selection can be enabled disabled using checkbox or keyboard key presses:
- Space - change state of selection to opposite
- Enter - enable selection
- Backspace - disable selection

```
|- Context
|- <Group 1> [x]
|  |- <Instance 1> [x]
|  |- <Instance 2> [x]
|  ...
|- <Group 2> [ ]
|  |- <Instance 3> [ ]
|  ...
...
```
"""
from __future__ import annotations

import collections
from typing import Optional

from qtpy import QtWidgets, QtCore, QtGui


from ayon_core.pipeline.create import (
    InstanceContextInfo,
    ParentFlags,
)
from ayon_core.pipeline.publish.report import CONTEXT_ID


from ayon_core.tools.utils import BaseClickableFrame
from ayon_core.ui.components import AYCheckBox, AYLabel
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.ui.variants import QFrameVariants
from ayon_core.tools.utils.lib import html_escape, checkstate_int_to_enum
from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.tools.publisher.models.create import (
    InstanceItem,
)
from ayon_core.tools.publisher.constants import (
    INSTANCE_ID_ROLE,
    SORT_VALUE_ROLE,
    IS_GROUP_ROLE,
    CONTEXT_LABEL,
    GROUP_ROLE,
    CONVERTER_IDENTIFIER_ROLE,
    CONVERTOR_ITEM_GROUP,
)

from .widgets import (
    AbstractInstanceView,
    InstancesSelection,
    get_instance_context_label,
    get_instance_group_name,
    instance_matches_filter_text,
    matches_filter_text,
)


class ListItemDelegate(QtWidgets.QStyledItemDelegate):
    """Delegate painting item backgrounds.

    Section headers (`IS_GROUP_ROLE`) and the context item are cards,
    selection and hover are painted here, so they don't spread over the
    indentation like the view's own item background.
    """
    radius = 4

    def __init__(self, parent):
        super().__init__(parent)

        # Same colors as cards in card view
        style_model = get_ayon_style().model

        def card_color(state: str) -> QtGui.QColor:
            style = style_model.get_style(
                "QFrame", QFrameVariants.Popover.value, state
            )
            return QtGui.QColor(style["background-color"])

        self._card_colors = (card_color("base"), card_color("hover"))
        self._selected_colors = (
            card_color("selected"), card_color("selected-hover")
        )

    def paint(self, painter, option, index):
        hovered = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        if index.data(IS_GROUP_ROLE):
            self._paint_bg(painter, option, self._card_colors[hovered])
            return

        if option.state & QtWidgets.QStyle.State_Selected:
            self._paint_bg(painter, option, self._selected_colors[hovered])
        elif index.data(INSTANCE_ID_ROLE) == CONTEXT_ID:
            self._paint_bg(painter, option, self._card_colors[hovered])
        elif hovered:
            self._paint_bg(painter, option, self._card_colors[0])
        super().paint(painter, option, index)

    def _paint_bg(self, painter, option, color):
        bg_rect = QtCore.QRectF(
            option.rect.left(), option.rect.top() + 1,
            option.rect.width(), option.rect.height() - 2
        )

        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(bg_rect, self.radius, self.radius)
        painter.restore()


class InstanceListItemWidget(QtWidgets.QWidget):
    """Widget with instance info drawn over delegate paint.

    This is required to be able to use custom checkbox on custom place.
    """
    active_changed = QtCore.Signal(str, bool)
    double_clicked = QtCore.Signal()

    def __init__(
        self,
        instance: InstanceItem,
        context_info: InstanceContextInfo,
        parent_is_active: bool,
        parent: QtWidgets.QWidget,
    ):
        super().__init__(parent)

        self._instance_id = instance.id

        instance_label = instance.label
        if instance_label is None:
            # Do not cause UI crash if label is 'None'
            instance_label = "No label"

        instance_label = html_escape(instance_label)

        product_name_label = QtWidgets.QLabel(instance_label, self)
        product_name_label.setObjectName("ListViewProductName")

        context_label = AYLabel(
            parent=self,
            dim=True,
            rel_text_size=-1,
            elide_mode=QtCore.Qt.ElideRight,
        )
        # Folder and task are aligned in rows under each other
        context_label.setAlignment(
            QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter
        )

        active_checkbox = AYCheckBox(self)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        # Checkbox and name aligned with the group rows
        layout.setContentsMargins(4, 4, 6, 4)
        layout.addWidget(product_name_label, 0)
        layout.addWidget(context_label, 1)
        layout.addWidget(active_checkbox, 0)

        for widget in (
            self,
            product_name_label,
            context_label,
            active_checkbox,
        ):
            widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        active_checkbox.stateChanged.connect(self._on_active_change)

        self._instance_label_widget = product_name_label
        self._context_label = context_label
        self._active_checkbox = active_checkbox
        self._update_context_label(instance)

        # Instance info
        self._has_valid_context = context_info.is_valid
        self._is_mandatory = instance.is_mandatory
        self._instance_is_active = instance.is_active
        self._parent_flags = instance.parent_flags

        # Parent active state is fluent and can change
        self._parent_is_active = parent_is_active

        # Widget logic info
        self._state = None
        self._toggle_is_enabled = True

        self._update_style_state()
        self._update_checkbox_state()

    def mouseDoubleClickEvent(self, event):
        widget = self.childAt(event.pos())
        super().mouseDoubleClickEvent(event)
        if widget is not self._active_checkbox:
            self.double_clicked.emit()

    def is_active(self) -> bool:
        """Instance is activated."""
        return self._active_checkbox.isChecked()

    def is_checkbox_enabled(self) -> bool:
        """Checkbox can be changed by user."""
        return (
            self._used_parent_active()
            and not self._is_mandatory
        )

    def set_active_toggle_enabled(self, enabled: bool) -> None:
        """Toggle can be available for user."""
        self._toggle_is_enabled = enabled
        self._update_checkbox_state()

    def set_active(self, new_value: Optional[bool]) -> None:
        """Change active state of instance and checkbox by user interaction.

        Args:
            new_value (Optional[bool]): New active state of instance. Toggle
                if is 'None'.

        """
        # Do not allow to change state if is mandatory or parent is not active
        if not self.is_checkbox_enabled():
            return

        if new_value is None:
            new_value = not self._active_checkbox.isChecked()
        # Update instance active state
        self._instance_is_active = new_value
        self._set_checked(new_value)

    def update_instance(
        self,
        instance: InstanceItem,
        context_info: InstanceContextInfo,
        parent_is_active: bool,
    ) -> None:
        """Update instance object."""
        # Check product name
        self._instance_id = instance.id
        label = instance.label
        if label != self._instance_label_widget.text():
            self._instance_label_widget.setText(html_escape(label))
        self._update_context_label(instance)

        self._is_mandatory = instance.is_mandatory
        self._instance_is_active = instance.is_active
        self._has_valid_context = context_info.is_valid
        self._parent_is_active = parent_is_active
        self._parent_flags = instance.parent_flags

        self._update_checkbox_state()
        self._update_style_state()

    def is_parent_active(self) -> bool:
        return self._parent_is_active

    def _update_context_label(self, instance: InstanceItem) -> None:
        self._context_label.setText(get_instance_context_label(instance))
        self._context_label.setToolTip(instance.folder_path or "")

    def _used_parent_active(self) -> bool:
        parent_enabled = True
        if self._parent_flags & ParentFlags.share_active:
            parent_enabled = self._parent_is_active
        return parent_enabled

    def set_parent_is_active(self, active: bool) -> None:
        if self._parent_is_active is active:
            return
        self._parent_is_active = active
        self._update_style_state()
        self._update_checkbox_state()

    def _set_checked(self, checked: bool) -> None:
        """Change checked state in UI without triggering checkstate change."""
        old_value = self._active_checkbox.isChecked()
        if checked is not old_value:
            self._active_checkbox.blockSignals(True)
            self._active_checkbox.setChecked(checked)
            self._active_checkbox.blockSignals(False)

    def _update_style_state(self) -> None:
        state = ""
        if not self._used_parent_active():
            state = "disabled"
        elif not self._has_valid_context:
            state = "invalid"

        if state == self._state:
            return
        self._state = state
        self._instance_label_widget.setProperty("state", state)
        self._instance_label_widget.style().polish(self._instance_label_widget)

    def _update_checkbox_state(self) -> None:
        parent_enabled = self._used_parent_active()

        self._active_checkbox.setEnabled(
            self._toggle_is_enabled
            and not self._is_mandatory
            and parent_enabled
        )
        # Hide checkbox for mandatory instances
        self._active_checkbox.setVisible(not self._is_mandatory)

        # Visually disable instance if parent is disabled
        checked = parent_enabled and self._instance_is_active
        self._set_checked(checked)

    def _on_active_change(self):
        self.active_changed.emit(
            self._instance_id, self._active_checkbox.isChecked()
        )


class ListContextWidget(QtWidgets.QFrame):
    """Context (or global attributes) widget."""
    double_clicked = QtCore.Signal()

    def __init__(self, parent):
        super().__init__(parent)

        label_widget = AYLabel(
            CONTEXT_LABEL,
            parent=self,
            icon="description",
            icon_size=16,
            icon_color=get_ayon_style().model.palette()[
                "--md-sys-color-on-surface-variant-dark"
            ],
        )

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(5, 4, 2, 4)
        layout.addWidget(
            label_widget, 1, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
        )

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        label_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        self.label_widget = label_widget

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        self.double_clicked.emit()


class InstanceListGroupWidget(BaseClickableFrame):
    """Widget representing group of instances.

    Has label of group and checkbox modifying all of its children.
    """
    toggle_requested = QtCore.Signal(str, int)
    expand_change_requested = QtCore.Signal(str)

    def __init__(self, group_name, parent):
        super().__init__(parent)
        self.setObjectName("InstanceListGroupWidget")

        self.group_name = group_name

        palette = get_ayon_style().model.palette()
        expand_label = AYLabel(
            parent=self,
            icon="chevron_right",
            icon_size=18,
            icon_color=palette["--md-sys-color-on-surface-variant-dark"],
        )
        name_label = AYLabel(group_name, parent=self)
        count_label = AYLabel(
            parent=self,
            rel_text_size=-1,
            text_color=get_ayon_style().model.palette()[
                "--md-ref-palette-neutral-variant50"
            ],
        )

        toggle_checkbox = AYCheckBox(self)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(4, 5, 6, 5)
        layout.addWidget(expand_label, 0)
        layout.addWidget(
            name_label, 0, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
        )
        layout.addStretch(1)
        layout.addWidget(
            count_label, 0, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter
        )
        layout.addWidget(toggle_checkbox, 0)

        name_label.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        toggle_checkbox.stateChanged.connect(self._on_checkbox_change)

        self._ignore_state_change = False

        self._expected_checkstate = None

        self.name_label = name_label
        self.count_label = count_label
        self.toggle_checkbox = toggle_checkbox
        self._expand_label = expand_label

    def set_count(self, active_count: int, count: int) -> None:
        self.count_label.setText(f"{active_count}/{count}")

    def set_expanded(self, expanded: bool) -> None:
        self._expand_label.set_icon(
            "expand_more" if expanded else "chevron_right"
        )

    def set_checkstate(self, state):
        """Change checkstate of "active" checkbox.

        Args:
            state(QtCore.Qt.CheckState): Checkstate of checkbox. Have 3
                variants Unchecked, Checked and PartiallyChecked.
        """

        if self.checkstate() == state:
            return
        self._ignore_state_change = True
        self.toggle_checkbox.setCheckState(state)
        self._ignore_state_change = False

    def checkstate(self):
        """Current checkstate of "active" checkbox."""

        return self.toggle_checkbox.checkState()

    def set_active_toggle_enabled(self, enabled):
        self.toggle_checkbox.setEnabled(enabled)

    def _on_checkbox_change(self, state):
        if not self._ignore_state_change:
            self.toggle_requested.emit(self.group_name, state)

    def _mouse_release_callback(self):
        self.expand_change_requested.emit(self.group_name)


class InstanceTreeView(QtWidgets.QTreeView):
    """View showing instances and their groups."""
    toggle_requested = QtCore.Signal(int)
    double_clicked = QtCore.Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.setIndentation(24)
        self.setObjectName("InstanceListView")
        self.setHeaderHidden(True)
        # Sections show their own expand icon
        self.setRootIsDecorated(False)
        self.setExpandsOnDoubleClick(False)
        self.setSelectionMode(
            QtWidgets.QAbstractItemView.ExtendedSelection
        )
        self.viewport().setMouseTracking(True)

    def get_selected_instance_ids(self) -> set[str]:
        """Ids of selected instances."""
        instance_ids = set()
        for index in self.selectionModel().selectedIndexes():
            if index.data(CONVERTER_IDENTIFIER_ROLE) is not None:
                continue

            instance_id = index.data(INSTANCE_ID_ROLE)
            if instance_id is not None:
                instance_ids.add(instance_id)
        return instance_ids

    def event(self, event):
        if not event.type() == QtCore.QEvent.KeyPress:
            pass

        elif event.key() == QtCore.Qt.Key_Space:
            self.toggle_requested.emit(-1)
            return True

        elif event.key() == QtCore.Qt.Key_Backspace:
            self.toggle_requested.emit(0)
            return True

        elif event.key() == QtCore.Qt.Key_Return:
            self.toggle_requested.emit(1)
            return True

        return super().event(event)


class InstanceListView(AbstractInstanceView):
    """Widget providing abstract methods of AbstractInstanceView for list view.

    This is public access to and from list view.
    """

    double_clicked = QtCore.Signal()

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        self._controller: AbstractPublisherFrontend = controller

        instance_view = InstanceTreeView(self)
        instance_delegate = ListItemDelegate(instance_view)
        instance_view.setItemDelegate(instance_delegate)
        instance_model = QtGui.QStandardItemModel()

        proxy_model = QtCore.QSortFilterProxyModel()
        proxy_model.setSourceModel(instance_model)
        proxy_model.setFilterCaseSensitivity(QtCore.Qt.CaseInsensitive)
        proxy_model.setSortRole(SORT_VALUE_ROLE)
        proxy_model.setFilterKeyColumn(0)
        proxy_model.setDynamicSortFilter(True)

        instance_view.setModel(proxy_model)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(instance_view)

        instance_view.selectionModel().selectionChanged.connect(
            self._on_selection_change
        )
        instance_view.toggle_requested.connect(self._on_toggle_request)
        instance_view.double_clicked.connect(self.double_clicked)
        instance_view.expanded.connect(
            lambda index: self._on_view_expand_change(index, True)
        )
        instance_view.collapsed.connect(
            lambda index: self._on_view_expand_change(index, False)
        )

        self._group_items = {}
        self._group_widgets = {}
        self._widgets_by_id: dict[str, InstanceListItemWidget] = {}
        self._items_by_id = {}
        self._parent_id_by_id = {}
        self._instance_ids_by_parent_id = collections.defaultdict(set)
        # Group by instance id for handling of active state
        self._group_by_instance_id = {}
        self._context_item = None
        self._context_widget = None
        self._missing_parent_item = None
        self._parent_grouping = True

        self._convertor_group_item = None
        self._convertor_group_widget = None
        self._convertor_items_by_id = {}

        self._filter_text: str = ""
        self._filtered_out_ids: set[str] = set()

        self._instance_view = instance_view
        self._instance_delegate = instance_delegate
        self._instance_model = instance_model
        self._proxy_model = proxy_model

        self._active_toggle_enabled = True

    def _on_toggle_request(self, toggle: int) -> None:
        if not self._active_toggle_enabled:
            return

        if toggle == -1:
            active = None
        elif toggle == 1:
            active = True
        else:
            active = False
        self._toggle_active_state(active)

    def _update_group_checkstate(self, group_name):
        """Update checkstate of one group."""
        widget = self._group_widgets.get(group_name)
        if widget is None:
            return

        activity = None
        count = 0
        active_count = 0
        for (
            instance_id, instance_group_name
        ) in self._group_by_instance_id.items():
            if instance_group_name != group_name:
                continue

            instance_widget = self._widgets_by_id.get(instance_id)
            if not instance_widget or instance_id in self._filtered_out_ids:
                continue

            count += 1
            is_active = int(instance_widget.is_active())
            active_count += is_active
            if activity is None:
                activity = is_active

            elif activity != is_active:
                activity = -1

        widget.set_count(active_count, count)
        if activity is None:
            return

        state = QtCore.Qt.PartiallyChecked
        if activity == 0:
            state = QtCore.Qt.Unchecked
        elif activity == 1:
            state = QtCore.Qt.Checked
        widget.set_checkstate(state)

    def refresh(self):
        """Refresh instances in the view."""
        # Sort view at the end of refresh
        # - is turned off until any change in view happens
        sort_at_the_end = False
        # Create or use already existing context item
        # - context widget does not change so we don't have to update anything
        if self._make_sure_context_item_exists():
            sort_at_the_end = True

        self._update_convertor_items_group()

        context_info_by_id = self._controller.get_instances_context_info()
        instance_items = self._controller.get_instance_items()
        # Prepare instances by their groups
        instances_by_group_name = collections.defaultdict(list)
        instances_by_parent_id = collections.defaultdict(list)
        instance_ids_by_parent_id = collections.defaultdict(set)
        group_names = set()
        instance_ids = set()
        for instance in instance_items:
            instance_ids.add(instance.id)
            instance_ids_by_parent_id[instance.parent_instance_id].add(
                instance.id
            )
            if instance.parent_instance_id:
                instances_by_parent_id[instance.parent_instance_id].append(
                    instance
                )
                if self._parent_grouping:
                    continue

            group_label = get_instance_group_name(instance, self.group_by)
            group_names.add(group_label)
            instances_by_group_name[group_label].append(instance)
            self._group_by_instance_id[instance.id] = group_label

        # Create new groups based on prepared `instances_by_group_name`
        if self._make_sure_groups_exists(group_names):
            sort_at_the_end = True

        # Remove groups that are not available anymore
        self._remove_groups_except(group_names)
        self._remove_instances_except(instance_items)

        expand_to_items = []
        widgets_by_id = {}
        group_items = [
            (
                self._group_widgets[group_name],
                instances_by_group_name[group_name],
                group_item,
            )
            for group_name, group_item in self._group_items.items()
        ]

        # Handle orphaned instances
        missing_parent_ids = set(instances_by_parent_id) - instance_ids
        if not missing_parent_ids:
            # Make sure the item is not in view if there are no orhpaned items
            self._remove_missing_parent_item()
        else:
            # Add orphaned group item and append them to 'group_items'
            orphans_item = self._add_missing_parent_item()
            for instance_id in missing_parent_ids:
                group_items.append((
                    None,
                    instances_by_parent_id[instance_id],
                    orphans_item,
                ))

        items_with_instance = {}
        # Process changes in each group item
        # - create new instance, update existing and remove not existing
        for group_widget, group_instances, group_item in group_items:
            # Group widget is not set if is orphaned
            #   - This might need to be changed in future if widget could
            #       be 'None'
            is_orpaned_item = group_widget is None

            # Collect all new instances by parent id
            # - 'None' is used if parent is group item
            new_items = collections.defaultdict(list)
            # Tuples of model item and instance itself
            for instance in group_instances:
                _queue = collections.deque()
                _queue.append((instance, group_item, None))
                while _queue:
                    instance, parent_item, parent_id = _queue.popleft()
                    instance_id = instance.id
                    # Remove group name from groups mapping
                    if parent_id is not None:
                        self._group_by_instance_id.pop(instance_id, None)

                    # Create new item and store it as new
                    item = self._items_by_id.get(instance_id)
                    if item is None:
                        item = QtGui.QStandardItem()
                        item.setData(instance_id, INSTANCE_ID_ROLE)
                        self._items_by_id[instance_id] = item
                        new_items[parent_id].append(item)

                    elif item.parent() is not parent_item:
                        current_parent = item.parent()
                        if current_parent is not None:
                            current_parent.takeRow(item.row())
                        new_items[parent_id].append(item)

                    self._parent_id_by_id[instance_id] = parent_id

                    items_with_instance[instance.id] = (
                        item,
                        instance,
                        is_orpaned_item,
                    )

                    # Same product names are sorted by their folder
                    item.setData(
                        f"{instance.product_name} {instance.folder_path}",
                        SORT_VALUE_ROLE,
                    )
                    item.setData(instance.product_name, GROUP_ROLE)

                    if not self._parent_grouping:
                        continue

                    children = instances_by_parent_id.pop(instance_id, [])
                    for child in children:
                        _queue.append((child, item, instance_id))

            # Process new instance items and add them to model and create
            #   their widgets
            if new_items:
                # Trigger sort at the end when new instances are available
                sort_at_the_end = True

                # Add items under group item
                for parent_id, items in new_items.items():
                    if parent_id is None or not self._parent_grouping:
                        parent_item = group_item
                    else:
                        parent_item = self._items_by_id[parent_id]

                    # 'appendRows' in Qt 5 doesn't set the model to
                    #   children of the items
                    for item in items:
                        parent_item.appendRow(item)

        ids_order = []
        ids_queue = collections.deque()
        ids_queue.extend(instance_ids_by_parent_id[None])
        # Orphaned instances and their children
        for parent_id in missing_parent_ids:
            ids_queue.extend(instance_ids_by_parent_id[parent_id])
        while ids_queue:
            parent_id = ids_queue.popleft()
            ids_order.append(parent_id)
            ids_queue.extend(instance_ids_by_parent_id[parent_id])
        ids_order.extend(set(items_with_instance) - set(ids_order))

        for instance_id in ids_order:
            item, instance, is_orpaned_item = items_with_instance[instance_id]
            context_info = context_info_by_id[instance.id]
            # TODO expand all parents
            if not context_info.is_valid:
                expand_to_items.append(item)

            parent_active = True
            if is_orpaned_item:
                parent_active = False

            parent_id = instance.parent_instance_id
            if parent_id:
                parent_widget = widgets_by_id.get(parent_id)
                parent_active = False
                if parent_widget is not None:
                    parent_active = parent_widget.is_active()
            item_index = self._instance_model.indexFromItem(item)
            proxy_index = self._proxy_model.mapFromSource(item_index)
            widget = self._instance_view.indexWidget(proxy_index)
            if isinstance(widget, InstanceListItemWidget):
                widget.update_instance(
                    instance,
                    context_info,
                    parent_active,
                )
            else:
                widget = InstanceListItemWidget(
                    instance,
                    context_info,
                    parent_active,
                    self._instance_view
                )
                widget.active_changed.connect(self._on_active_changed)
                widget.double_clicked.connect(self.double_clicked)
                self._instance_view.setIndexWidget(proxy_index, widget)
            widget.set_active_toggle_enabled(
                self._active_toggle_enabled
            )

            widgets_by_id[instance.id] = widget
            self._widgets_by_id.pop(instance.id, None)

        for widget in self._widgets_by_id.values():
            widget.setVisible(False)
            widget.deleteLater()

        self._widgets_by_id = widgets_by_id
        self._instance_ids_by_parent_id = instance_ids_by_parent_id

        # Set checkstate of group checkbox
        for group_name in self._group_items:
            self._update_group_checkstate(group_name)

        # Expand items marked for expanding
        items_to_expand = []
        _marked_ids = set()
        for item in expand_to_items:
            parent = item.parent()
            _items = []
            while True:
                # Parent is not set or is group (groups are separate)
                if parent is None or parent.data(IS_GROUP_ROLE):
                    break
                instance_id = parent.data(INSTANCE_ID_ROLE)
                # Parent was already marked for expanding
                if instance_id in _marked_ids:
                    break
                _marked_ids.add(instance_id)
                _items.append(parent)
                parent = parent.parent()

            items_to_expand.extend(reversed(_items))

        for item in items_to_expand:
            proxy_index = self._proxy_model.mapFromSource(item.index())
            self._instance_view.expand(proxy_index)

        # Trigger sort at the end of refresh
        if sort_at_the_end:
            self._proxy_model.sort(0)

        self._apply_filter()

    def _make_sure_context_item_exists(self) -> bool:
        if self._context_item is not None:
            return False

        root_item = self._instance_model.invisibleRootItem()
        context_item = QtGui.QStandardItem()
        # Sort values of top level items are strings to compare them
        #   reliably, context is first, convertors and groups follow
        context_item.setData("0", SORT_VALUE_ROLE)
        context_item.setData(CONTEXT_ID, INSTANCE_ID_ROLE)

        root_item.appendRow(context_item)

        index = self._instance_model.index(
            context_item.row(), context_item.column()
        )
        proxy_index = self._proxy_model.mapFromSource(index)
        widget = ListContextWidget(self._instance_view)
        widget.double_clicked.connect(self.double_clicked)
        self._instance_view.setIndexWidget(proxy_index, widget)

        self._context_widget = widget
        self._context_item = context_item
        return True

    def _update_convertor_items_group(self) -> bool:
        created_new_items = False
        convertor_items_by_id = self._controller.get_convertor_items()
        group_item = self._convertor_group_item
        if not convertor_items_by_id and group_item is None:
            return created_new_items

        root_item = self._instance_model.invisibleRootItem()
        if not convertor_items_by_id:
            root_item.takeRow(group_item.row())
            self._convertor_group_widget.deleteLater()
            self._convertor_group_widget = None
            self._convertor_items_by_id = {}
            return created_new_items

        if group_item is None:
            created_new_items = True
            group_item = QtGui.QStandardItem()
            group_item.setData(CONVERTOR_ITEM_GROUP, GROUP_ROLE)
            group_item.setData("1", SORT_VALUE_ROLE)
            group_item.setData(True, IS_GROUP_ROLE)
            group_item.setFlags(QtCore.Qt.ItemIsEnabled)

            root_item.appendRow(group_item)

            index = self._instance_model.index(
                group_item.row(), group_item.column()
            )
            proxy_index = self._proxy_model.mapFromSource(index)
            widget = InstanceListGroupWidget(
                CONVERTOR_ITEM_GROUP, self._instance_view
            )
            widget.toggle_checkbox.setVisible(False)
            widget.expand_change_requested.connect(
                lambda: self._toggle_item_expanded(
                    self._convertor_group_item
                )
            )

            self._instance_view.setIndexWidget(proxy_index, widget)

            self._convertor_group_item = group_item
            self._convertor_group_widget = widget

        for row in reversed(range(group_item.rowCount())):
            child_item = group_item.child(row)
            child_identifier = child_item.data(CONVERTER_IDENTIFIER_ROLE)
            if child_identifier not in convertor_items_by_id:
                self._convertor_items_by_id.pop(child_identifier, None)
                group_item.takeRow(row)

        new_items = []
        for identifier, convertor_item in convertor_items_by_id.items():
            item = self._convertor_items_by_id.get(identifier)
            if item is None:
                created_new_items = True
                item = QtGui.QStandardItem(convertor_item.label)
                new_items.append(item)
            item.setData(convertor_item.id, INSTANCE_ID_ROLE)
            item.setData(convertor_item.label, SORT_VALUE_ROLE)
            item.setData(CONVERTOR_ITEM_GROUP, GROUP_ROLE)
            item.setData(
                convertor_item.identifier, CONVERTER_IDENTIFIER_ROLE
            )
            self._convertor_items_by_id[identifier] = item

        if new_items:
            group_item.appendRows(new_items)

        return created_new_items

    def _make_sure_groups_exists(self, group_names: set[str]) -> bool:
        new_group_items = []
        for group_name in group_names:
            if group_name in self._group_items:
                continue

            group_item = QtGui.QStandardItem()
            group_item.setData(group_name, GROUP_ROLE)
            group_item.setData(f"2{group_name}", SORT_VALUE_ROLE)
            group_item.setData(True, IS_GROUP_ROLE)
            group_item.setFlags(QtCore.Qt.ItemIsEnabled)
            self._group_items[group_name] = group_item
            new_group_items.append(group_item)

        # Add new group items to root item if there are any
        if not new_group_items:
            return False

        # Access to root item of main model
        root_item = self._instance_model.invisibleRootItem()
        root_item.appendRows(new_group_items)

        # Create widget for each new group item and store it for future usage
        for group_item in new_group_items:
            index = self._instance_model.index(
                group_item.row(), group_item.column()
            )
            proxy_index = self._proxy_model.mapFromSource(index)
            group_name = group_item.data(GROUP_ROLE)
            widget = InstanceListGroupWidget(group_name, self._instance_view)
            widget.set_active_toggle_enabled(
                self._active_toggle_enabled
            )
            widget.toggle_requested.connect(self._on_group_toggle_request)
            widget.expand_change_requested.connect(
                self._on_expand_toggle_request
            )
            self._group_widgets[group_name] = widget
            self._instance_view.setIndexWidget(proxy_index, widget)

        return True

    def _remove_groups_except(self, group_names: set[str]) -> None:
        # Remove groups that are not available anymore
        root_item = self._instance_model.invisibleRootItem()
        for group_name in tuple(self._group_items.keys()):
            if group_name in group_names:
                continue

            group_item = self._group_items.pop(group_name)
            root_item.takeRow(group_item.row())
            widget = self._group_widgets.pop(group_name)
            widget.setVisible(False)
            widget.deleteLater()

    def _remove_instances_except(self, instance_items: list[InstanceItem]):
        parent_id_by_id = {
            item.id: item.parent_instance_id
            for item in instance_items
        }
        instance_ids = set(parent_id_by_id)
        all_removed_ids = set(self._items_by_id) - instance_ids
        queue = collections.deque()
        for group_item in self._group_items.values():
            queue.append((group_item, None))
        while queue:
            parent_item, parent_id = queue.popleft()
            children = [
                parent_item.child(row)
                for row in range(parent_item.rowCount())
            ]
            for child in children:
                instance_id = child.data(INSTANCE_ID_ROLE)
                if instance_id not in parent_id_by_id:
                    parent_item.takeRow(child.row())
                elif parent_id != parent_id_by_id[instance_id]:
                    parent_item.takeRow(child.row())

                queue.append((child, instance_id))

        for instance_id in all_removed_ids:
            self._items_by_id.pop(instance_id)
            self._parent_id_by_id.pop(instance_id)
            self._group_by_instance_id.pop(instance_id, None)
            widget = self._widgets_by_id.pop(instance_id, None)
            if widget is not None:
                widget.setVisible(False)
                widget.deleteLater()

    def _add_missing_parent_item(self) -> QtGui.QStandardItem:
        label = "! Orphaned instances !"
        if self._missing_parent_item is None:
            item = QtGui.QStandardItem()
            item.setData(label, GROUP_ROLE)
            item.setData("_", SORT_VALUE_ROLE)
            item.setData(True, IS_GROUP_ROLE)
            item.setFlags(QtCore.Qt.ItemIsEnabled)
            self._missing_parent_item = item

        if self._missing_parent_item.row() < 0:
            root_item = self._instance_model.invisibleRootItem()
            root_item.appendRow(self._missing_parent_item)
            index = self._missing_parent_item.index()
            proxy_index = self._proxy_model.mapFromSource(index)
            widget = InstanceListGroupWidget(label, self._instance_view)
            widget.toggle_checkbox.setVisible(False)
            widget.expand_change_requested.connect(
                lambda: self._toggle_item_expanded(
                    self._missing_parent_item
                )
            )
            self._instance_view.setIndexWidget(proxy_index, widget)
        return self._missing_parent_item

    def _remove_missing_parent_item(self) -> None:
        if self._missing_parent_item is None:
            return

        row = self._missing_parent_item.row()
        if row < 0:
            return

        parent = self._missing_parent_item.parent()
        if parent is None:
            parent = self._instance_model.invisibleRootItem()
        index = self._missing_parent_item.index()
        proxy_index = self._proxy_model.mapFromSource(index)
        widget = self._instance_view.indexWidget(proxy_index)
        if widget is not None:
            widget.setVisible(False)
            widget.deleteLater()
        parent.takeRow(self._missing_parent_item.row())
        _queue = collections.deque()
        _queue.append(self._missing_parent_item)
        while _queue:
            item = _queue.popleft()
            for _ in range(item.rowCount()):
                child = item.child(0)
                _queue.append(child)
                item.takeRow(0)

        self._missing_parent_item = None

    def refresh_instance_states(
        self, instance_ids: set[str] | None = None
    ) -> None:
        """Trigger update of all instances."""
        if instance_ids is not None:
            instance_ids = set(instance_ids)

        context_info_by_id = self._controller.get_instances_context_info(
            instance_ids
        )
        instance_items_by_id = self._controller.get_instance_items_by_id(
            instance_ids
        )

        # Traverse whole hierarchy, active state of an instance may affect
        #   all its descendants
        _queue = collections.deque(self._get_root_ids_with_active())
        while _queue:
            children_ids, parent_active = _queue.popleft()
            for instance_id in children_ids:
                widget = self._widgets_by_id.get(instance_id)
                if widget is None:
                    continue
                instance_item = instance_items_by_id.get(instance_id)
                if instance_item is not None:
                    widget.update_instance(
                        instance_item,
                        context_info_by_id[instance_id],
                        parent_active,
                    )
                else:
                    widget.set_parent_is_active(parent_active)

                children = self._instance_ids_by_parent_id.get(instance_id)
                if children:
                    _queue.append((set(children), widget.is_active()))

        self._apply_filter()

    def set_filter_text(self, text: str) -> None:
        if text == self._filter_text:
            return
        self._filter_text = text
        self._apply_filter()

    def _apply_filter(self) -> None:
        filter_text = self._filter_text
        filtered_out_ids = set()
        if filter_text:
            if not matches_filter_text(filter_text, CONTEXT_LABEL):
                filtered_out_ids.add(CONTEXT_ID)
            filtered_out_ids.update(
                instance.id
                for instance in self._controller.get_instance_items()
                if not instance_matches_filter_text(filter_text, instance)
            )
        self._filtered_out_ids = filtered_out_ids

        hidden_selection = QtCore.QItemSelection()
        self._update_rows_visibility(QtCore.QModelIndex(), hidden_selection)
        if not hidden_selection.isEmpty():
            self._instance_view.selectionModel().select(
                hidden_selection,
                QtCore.QItemSelectionModel.Deselect
                | QtCore.QItemSelectionModel.Rows,
            )

        for group_name in self._group_items:
            self._update_group_checkstate(group_name)

    def _update_rows_visibility(
        self,
        parent_index: QtCore.QModelIndex,
        hidden_selection: QtCore.QItemSelection,
    ) -> bool:
        """Hide rows filtered out, parents of visible rows stay visible.

        Parents of visible rows are expanded while filtering.

        Returns:
            bool: Any row under the parent is visible.

        """
        selection_model = self._instance_view.selectionModel()
        any_visible = False
        for row in range(self._proxy_model.rowCount(parent_index)):
            index = self._proxy_model.index(row, 0, parent_index)
            visible = self._update_rows_visibility(index, hidden_selection)
            if visible and self._filter_text:
                self._instance_view.expand(index)
            item_id = index.data(INSTANCE_ID_ROLE)
            if item_id is None:
                visible = visible or not self._filter_text
            elif item_id not in self._filtered_out_ids:
                visible = True
            self._instance_view.setRowHidden(row, parent_index, not visible)
            if not visible and selection_model.isSelected(index):
                hidden_selection.select(index, index)
            any_visible = any_visible or visible
        return any_visible

    def _get_root_ids_with_active(self) -> list[tuple[set[str], bool]]:
        """Top level instance ids with their parent active state.

        Orphaned instances, which parent is not available, are considered
            to have inactive parent.

        Returns:
            list[tuple[set[str], bool]]: Instance ids with parent active
                state.

        """
        output = [(set(self._instance_ids_by_parent_id.get(None, ())), True)]
        for parent_id, children_ids in self._instance_ids_by_parent_id.items():
            if parent_id is not None and parent_id not in self._widgets_by_id:
                output.append((set(children_ids), False))
        return output

    def parent_grouping_enabled(self) -> bool:
        return self._parent_grouping

    def set_parent_grouping(self, parent_grouping: bool) -> None:
        self._parent_grouping = parent_grouping

    def _on_active_changed(
        self, changed_instance_id: str, new_value: bool
    ) -> None:
        self._toggle_active_state(new_value, changed_instance_id)

    def _toggle_active_state(
        self,
        new_value: bool | None,
        active_id: str | None = None,
        instance_ids: set[str] | None = None,
    ) -> None:
        if instance_ids is None:
            instance_ids = self.get_selected_items().instance_ids
        if active_id and active_id not in instance_ids:
            instance_ids = {active_id}

        active_by_id = {}
        _queue = collections.deque(self._get_root_ids_with_active())

        while _queue:
            children_ids, parent_active = _queue.popleft()
            for instance_id in children_ids:
                widget = self._widgets_by_id.get(instance_id)
                if widget is None:
                    continue
                widget.set_parent_is_active(parent_active)
                # Skip instances that can't be changed by user (mandatory,
                #   or disabled by parent)
                if (
                    instance_id in instance_ids
                    and widget.is_checkbox_enabled()
                ):
                    value = new_value
                    if value is None:
                        value = not widget.is_active()
                    widget.set_active(value)
                    active_by_id[instance_id] = value

                children = set(
                    self._instance_ids_by_parent_id.get(instance_id, ())
                )
                if children:
                    _queue.append((children, widget.is_active()))

        self._controller.set_instances_active_state(active_by_id)

        group_names = set()
        for instance_id in active_by_id:
            group_name = self._group_by_instance_id.get(instance_id)
            if group_name is not None:
                group_names.add(group_name)

        for group_name in group_names:
            self._update_group_checkstate(group_name)

    def _on_selection_change(self, *_args):
        self.selection_changed.emit()

    def _on_expand_toggle_request(self, group_name: str) -> None:
        self._toggle_item_expanded(self._group_items.get(group_name))

    def _toggle_item_expanded(self, item: QtGui.QStandardItem | None) -> None:
        if item is None:
            return
        proxy_index = self._proxy_model.mapFromSource(item.index())
        new_state = not self._instance_view.isExpanded(proxy_index)
        self._instance_view.setExpanded(proxy_index, new_state)

    def _on_view_expand_change(
        self, proxy_index: QtCore.QModelIndex, expanded: bool
    ) -> None:
        widget = self._instance_view.indexWidget(proxy_index)
        if isinstance(widget, InstanceListGroupWidget):
            widget.set_expanded(expanded)

    def _on_group_toggle_request(
        self, group_name: str, state: int | QtCore.Qt.CheckState
    ) -> None:
        state = checkstate_int_to_enum(state)
        if state == QtCore.Qt.PartiallyChecked:
            return

        group_item = self._group_items.get(group_name)
        if not group_item:
            return

        active = state == QtCore.Qt.Checked

        instance_ids = set()
        for row in range(group_item.rowCount()):
            child = group_item.child(row)
            instance_id = child.data(INSTANCE_ID_ROLE)
            if instance_id not in self._filtered_out_ids:
                instance_ids.add(instance_id)

        self._toggle_active_state(active, instance_ids=instance_ids)

    def has_items(self) -> bool:
        if self._convertor_group_widget is not None:
            return True
        if self._group_items:
            return True
        return False

    def get_selected_items(self) -> InstancesSelection:
        """Get selected instance ids and context selection.

        Returns:
            InstancesSelection: Selected instance ids, boolean if context is
                selected and selected convertor ids.

        """
        output = InstancesSelection()

        for index in self._instance_view.selectionModel().selectedIndexes():
            convertor_identifier = index.data(CONVERTER_IDENTIFIER_ROLE)
            if convertor_identifier is not None:
                output.convertor_identifiers.add(convertor_identifier)
                continue

            instance_id = index.data(INSTANCE_ID_ROLE)
            if not output.context_selected and instance_id == CONTEXT_ID:
                output.context_selected = True

            elif instance_id is not None:
                output.instance_ids.add(instance_id)

        return output

    def set_selected_items(self, selection: InstancesSelection) -> None:
        current_selection = self.get_selected_items()
        if selection == current_selection:
            return

        view = self._instance_view
        src_model = self._instance_model
        proxy_model = self._proxy_model

        select_indexes = []

        select_queue = collections.deque()
        select_queue.append(
            (src_model.invisibleRootItem(), [])
        )
        while select_queue:
            queue_item = select_queue.popleft()
            item, parent_items = queue_item

            if item.hasChildren():
                new_parent_items = list(parent_items)
                new_parent_items.append(item)
                for row in range(item.rowCount()):
                    select_queue.append(
                        (item.child(row), list(new_parent_items))
                    )

            convertor_identifier = item.data(CONVERTER_IDENTIFIER_ROLE)

            select = False
            expand_parent = True
            if convertor_identifier is not None:
                if convertor_identifier in selection.convertor_identifiers:
                    select = True
            else:
                instance_id = item.data(INSTANCE_ID_ROLE)
                if instance_id == CONTEXT_ID:
                    if selection.context_selected:
                        select = True
                        expand_parent = False

                elif instance_id in selection.instance_ids:
                    select = True

            if not select:
                continue

            select_indexes.append(item.index())
            if not expand_parent:
                continue

            for parent_item in parent_items:
                index = parent_item.index()
                proxy_index = proxy_model.mapFromSource(index)
                if not view.isExpanded(proxy_index):
                    view.expand(proxy_index)

        selection_model = view.selectionModel()
        if not select_indexes:
            selection_model.clear()
            return

        item_selection = QtCore.QItemSelection()
        for index in select_indexes:
            proxy_index = proxy_model.mapFromSource(index)
            item_selection.select(proxy_index, proxy_index)

        selection_model.setCurrentIndex(
            proxy_model.mapFromSource(select_indexes[-1]),
            QtCore.QItemSelectionModel.NoUpdate
        )
        selection_model.select(
            item_selection,
            QtCore.QItemSelectionModel.ClearAndSelect
            | QtCore.QItemSelectionModel.Rows
        )

    def set_active_toggle_enabled(self, enabled: bool) -> None:
        if self._active_toggle_enabled is enabled:
            return

        self._active_toggle_enabled = enabled
        for widget in self._widgets_by_id.values():
            if isinstance(widget, InstanceListItemWidget):
                widget.set_active_toggle_enabled(enabled)

        for widget in self._group_widgets.values():
            if isinstance(widget, InstanceListGroupWidget):
                widget.set_active_toggle_enabled(enabled)
