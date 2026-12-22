from __future__ import annotations

import re
import copy
import collections
import typing

from qtpy import QtWidgets, QtCore, QtGui
from qtmaterialsymbols import get_icon

from ayon_core.lib import TemplateUnsolved
from ayon_core.pipeline.create import (
    PRODUCT_NAME_ALLOWED_SYMBOLS,
    TaskNotSetError,
)
from ayon_core.tools.utils import (
    ComboBox,
    PlaceholderLineEdit,
    BaseClickableFrame,
    set_style_property,
)
from ayon_core.tools.publisher.abstract import (
    AbstractPublisherFrontend,
    CardMessageTypes,
)
from ayon_core.tools.publisher.constants import VARIANT_TOOLTIP
from ayon_core.ui.components import AYLabel
from ayon_core.ui.style_types import get_ayon_style

from .folders_dialog import FoldersDialog
from .tasks_model import TasksModel
from .widgets import ClickableLineEdit, get_creator_qt_icon

if typing.TYPE_CHECKING:
    from typing import Literal

    from ayon_core.tools.publisher.abstract import InstanceItem

    StyleState = Literal["", "invalid"]


class FoldersFields(BaseClickableFrame):
    """Field where folder path of selected instance/s is showed.

    Click on the field will trigger `FoldersDialog`.
    """
    value_changed = QtCore.Signal()

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)
        self.setObjectName("FolderPathInputWidget")

        # Don't use 'self' for parent!
        # - this widget has specific styles
        dialog = FoldersDialog(controller, parent)

        name_input = ClickableLineEdit(self)
        name_input.setObjectName("FolderPathInput")

        icon_color = get_ayon_style().model.palette()[
            "--md-sys-color-on-surface-variant-dark"
        ]
        icon = get_icon("folder_open", color=icon_color)
        icon_btn = QtWidgets.QPushButton(self)
        icon_btn.setToolTip("Choose folder")
        icon_btn.setIcon(icon)
        icon_btn.setObjectName("FolderPathInputButton")

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(name_input, 1)
        layout.addWidget(icon_btn, 0)

        # Make sure all widgets are vertically extended to highest widget
        for widget in (
            name_input,
            icon_btn
        ):
            size_policy = widget.sizePolicy()
            size_policy.setVerticalPolicy(
                QtWidgets.QSizePolicy.MinimumExpanding)
            widget.setSizePolicy(size_policy)
        name_input.clicked.connect(self._mouse_release_callback)
        icon_btn.clicked.connect(self._mouse_release_callback)
        dialog.finished.connect(self._on_dialog_finish)

        self._controller: AbstractPublisherFrontend = controller
        self._dialog = dialog
        self._name_input = name_input
        self._icon_btn = icon_btn

        self._origin_value = set()
        self._origin_selection = set()
        self._selected_items = set()
        self._has_value_changed = False
        self._is_valid = True
        self._multiselection_text = None

    def set_multiselection_text(self, text: str) -> None:
        """Change text for multiselection of different folders.

        When there are selected multiple instances at once and they don't have
        same folder in context.
        """
        self._multiselection_text = text

    def _on_dialog_finish(self, result):
        if not result:
            return

        folder_path = self._dialog.get_selected_folder_path()
        if folder_path is None:
            return

        self._selected_items = {folder_path}
        self._has_value_changed = (
            self._origin_value != self._selected_items
        )
        self.set_text(folder_path)
        self._set_is_valid(True)

        self.value_changed.emit()

    def _mouse_release_callback(self):
        self._dialog.set_selected_folders(self._selected_items)
        self._dialog.open()

    def _set_is_valid(self, valid: bool) -> None:
        if valid == self._is_valid:
            return
        self._is_valid = valid
        state: StyleState = ""
        if not valid:
            state = "invalid"
        self._set_state_property(state)

    def _set_state_property(self, state: StyleState) -> None:
        set_style_property(self, "state", state)
        set_style_property(self._name_input, "state", state)
        set_style_property(self._icon_btn, "state", state)

    def is_valid(self) -> bool:
        """Is folder valid."""
        return self._is_valid

    def has_value_changed(self) -> bool:
        """Value of folder has changed."""
        return self._has_value_changed

    def get_selected_items(self) -> set[str]:
        """Selected folder paths."""
        return set(self._selected_items)

    def set_text(self, text: str) -> None:
        """Set text in text field.

        Does not change selected items (folders).
        """
        self._name_input.setText(text)
        self._name_input.end(False)

    def set_selected_items(
        self, folder_paths: set[str] | None = None
    ) -> None:
        """Set folder paths for selection of instances.

        Passed folder paths are validated and if there are 2 or more different
        folder paths then multiselection text is shown.

        Args:
            folder_paths (set[str] | None): Set of folder paths.

        """
        if folder_paths is None:
            folder_paths = set()

        self._has_value_changed = False
        self._origin_value = set(folder_paths)
        self._selected_items = set(folder_paths)
        is_valid = self._controller.are_folder_paths_valid(folder_paths)
        if not folder_paths:
            self.set_text("")

        elif len(folder_paths) == 1:
            folder_path = tuple(folder_paths)[0]
            self.set_text(folder_path)
        else:
            multiselection_text = self._multiselection_text
            if multiselection_text is None:
                multiselection_text = "|".join(folder_paths)
            self.set_text(multiselection_text)

        self._set_is_valid(is_valid)

    def reset_to_origin(self) -> None:
        """Change to folder paths set with last `set_selected_items` call."""
        self.set_selected_items(self._origin_value)

    def confirm_value(self) -> None:
        self._origin_value = copy.deepcopy(self._selected_items)
        self._has_value_changed = False


class TasksComboboxProxy(QtCore.QSortFilterProxyModel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._filter_empty = False

    def set_filter_empty(self, filter_empty):
        if self._filter_empty is filter_empty:
            return
        self._filter_empty = filter_empty
        self.invalidate()

    def filterAcceptsRow(self, source_row, parent_index):
        if self._filter_empty:
            model = self.sourceModel()
            source_index = model.index(
                source_row, self.filterKeyColumn(), parent_index
            )
            if not source_index.data(QtCore.Qt.DisplayRole):
                return False
        return True


class TasksCombobox(ComboBox):
    """Combobox to show tasks for selected instances.

    Combobox gives ability to select only from intersection of task names for
    folder paths in selected instances.

    If folder paths in selected instances does not have same tasks
     then combobox will be empty.
    """
    value_changed = QtCore.Signal()

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)
        self.setObjectName("TasksCombobox")

        model = TasksModel(controller, True)
        proxy_model = TasksComboboxProxy()
        proxy_model.setSourceModel(model)
        self.setModel(proxy_model)

        self.currentIndexChanged.connect(self._on_index_change)

        self._model = model
        self._proxy_model = proxy_model
        self._origin_value = []
        self._origin_selection = []
        self._selected_items = []
        self._has_value_changed = False
        self._ignore_index_change = False
        self._multiselection_text = None
        self._is_valid = True

        self._text = None

        # Make sure combobox is extended horizontally
        size_policy = self.sizePolicy()
        size_policy.setHorizontalPolicy(
            QtWidgets.QSizePolicy.MinimumExpanding)
        self.setSizePolicy(size_policy)

    def set_invalid_empty_task(self, invalid=True):
        self._proxy_model.set_filter_empty(invalid)
        if invalid:
            self._set_is_valid(False)
            self.set_text(
                "< One or more products require Task selected >"
            )
        else:
            self.set_text(None)

    def set_multiselection_text(self, text):
        """Change text shown when multiple different tasks are in context."""
        self._multiselection_text = text

    def _on_index_change(self):
        if self._ignore_index_change:
            return

        self.set_text(None)
        text = self.currentText()
        idx = self.findText(text)
        if idx < 0:
            return

        self._set_is_valid(True)
        self._selected_items = [text]
        self._has_value_changed = (
            self._origin_selection != self._selected_items
        )

        self.value_changed.emit()

    def set_text(self, text):
        """Set context shown in combobox without changing selected items."""
        if text == self._text:
            return

        self._text = text
        self.repaint()

    def paintEvent(self, event):
        """Paint custom text without using QLineEdit.

        The easiest way how to draw custom text in combobox and keep combobox
        properties and event handling.
        """
        painter = QtGui.QPainter(self)
        painter.setPen(self.palette().color(QtGui.QPalette.Text))
        opt = QtWidgets.QStyleOptionComboBox()
        self.initStyleOption(opt)
        if self._text is not None:
            opt.currentText = self._text

        style = self.style()
        style.drawComplexControl(
            QtWidgets.QStyle.CC_ComboBox, opt, painter, self
        )
        style.drawControl(
            QtWidgets.QStyle.CE_ComboBoxLabel, opt, painter, self
        )
        painter.end()

    def is_valid(self):
        """Are all selected items valid."""
        return self._is_valid

    def has_value_changed(self):
        """Did selection of task changed."""
        return self._has_value_changed

    def _set_is_valid(self, valid):
        if valid == self._is_valid:
            return
        self._is_valid = valid
        state = ""
        if not valid:
            state = "invalid"
        self._set_state_property(state)

    def _set_state_property(self, state):
        current_value = self.property("state")
        if current_value != state:
            self.setProperty("state", state)
            self.style().polish(self)

    def get_selected_items(self):
        """Get selected tasks.

        If value has changed then will return list with single item.

        Returns:
            list: Selected tasks.
        """
        return list(self._selected_items)

    def set_folder_paths(self, folder_paths: set[str]) -> None:
        """Set folder paths for which should show tasks."""
        self._ignore_index_change = True

        self._model.set_folder_paths(folder_paths)
        self._proxy_model.set_filter_empty(False)
        self._proxy_model.sort(0)

        self._ignore_index_change = False

        # It is a bug if not exactly one folder got here
        if len(folder_paths) != 1:
            self.set_selected_item("")
            self._set_is_valid(False)
            return

        folder_path = tuple(folder_paths)[0]

        is_valid = False
        if self._selected_items:
            is_valid = True

        valid_task_names = []
        for task_name in self._selected_items:
            _is_valid = self._model.is_task_name_valid(folder_path, task_name)
            if _is_valid:
                valid_task_names.append(task_name)
            else:
                is_valid = _is_valid

        self._selected_items = valid_task_names
        if len(self._selected_items) == 0:
            self.set_selected_item("")

        elif len(self._selected_items) == 1:
            self.set_selected_item(self._selected_items[0])

        else:
            multiselection_text = self._multiselection_text
            if multiselection_text is None:
                multiselection_text = "|".join(self._selected_items)
            self.set_selected_item(multiselection_text)

        self._set_is_valid(is_valid)

    def confirm_value(self, folder_paths):
        new_task_name = self._selected_items[0]
        self._origin_value = [
            (folder_path, new_task_name)
            for folder_path in folder_paths
        ]
        self._origin_selection = copy.deepcopy(self._selected_items)
        self._has_value_changed = False

    def set_selected_items(self, folder_task_combinations=None):
        """Set items for selected instances.

        Args:
            folder_task_combinations (list): List of tuples. Each item in
                the list contain folder path and task name.
        """
        self._proxy_model.set_filter_empty(False)
        self._proxy_model.sort(0)

        if folder_task_combinations is None:
            folder_task_combinations = []

        task_names = set()
        task_names_by_folder_path = collections.defaultdict(set)
        for folder_path, task_name in folder_task_combinations:
            task_names.add(task_name)
            task_names_by_folder_path[folder_path].add(task_name)
        folder_paths = set(task_names_by_folder_path.keys())

        self._ignore_index_change = True

        self._model.set_folder_paths(folder_paths)

        self._has_value_changed = False

        self._origin_value = copy.deepcopy(folder_task_combinations)

        self._origin_selection = list(task_names)
        self._selected_items = list(task_names)
        # Reset current index
        self.setCurrentIndex(-1)
        is_valid = True
        if not task_names:
            self.set_selected_item("")

        elif len(task_names) == 1:
            task_name = tuple(task_names)[0]
            idx = self.findText(task_name)
            is_valid = not idx < 0
            if not is_valid and len(folder_paths) > 1:
                is_valid = self._validate_task_names_by_folder_paths(
                    task_names_by_folder_path
                )
            self.set_selected_item(task_name)

        else:
            for task_name in task_names:
                idx = self.findText(task_name)
                is_valid = not idx < 0
                if not is_valid:
                    break

            if not is_valid and len(folder_paths) > 1:
                is_valid = self._validate_task_names_by_folder_paths(
                    task_names_by_folder_path
                )
            multiselection_text = self._multiselection_text
            if multiselection_text is None:
                multiselection_text = "|".join(task_names)
            self.set_selected_item(multiselection_text)

        self._set_is_valid(is_valid)

        self._ignore_index_change = False

        self.value_changed.emit()

    def _validate_task_names_by_folder_paths(self, task_names_by_folder_path):
        for folder_path, task_names in task_names_by_folder_path.items():
            for task_name in task_names:
                if not self._model.is_task_name_valid(folder_path, task_name):
                    return False
        return True

    def set_selected_item(self, item_name):
        """Set task which is set on selected instance.

        Args:
            item_name(str): Task name which should be selected.
        """
        idx = self.findText(item_name)
        # Set current index (must be set to -1 if is invalid)
        self.setCurrentIndex(idx)
        self.set_text(item_name)

    def reset_to_origin(self):
        """Change to task names set with last `set_selected_items` call."""
        self.set_selected_items(self._origin_value)


class VariantInputWidget(PlaceholderLineEdit):
    """Input widget for variant.

    Signal 'value_changed' is emitted on each text change, signal
    'value_committed' when user finished editing (Enter or focus out)
    or stopped typing for a while.
    """
    value_changed = QtCore.Signal()
    value_committed = QtCore.Signal()

    # Commit value after this time (ms) from last text change
    commit_delay = 1000

    def __init__(self, parent):
        super().__init__(parent)

        self.setObjectName("VariantInput")
        self.setToolTip(VARIANT_TOOLTIP)

        commit_timer = QtCore.QTimer(self)
        commit_timer.setSingleShot(True)
        commit_timer.setInterval(self.commit_delay)
        commit_timer.timeout.connect(self._on_editing_finished)
        self._commit_timer = commit_timer

        name_pattern = "^[{}]*$".format(PRODUCT_NAME_ALLOWED_SYMBOLS)
        self._name_pattern = name_pattern
        self._compiled_name_pattern = re.compile(name_pattern)

        self._origin_value = []
        self._current_value = []

        self._ignore_value_change = False
        self._has_value_changed = False
        self._multiselection_text = None

        self._is_valid = True

        self.textChanged.connect(self._on_text_change)
        self.editingFinished.connect(self._on_editing_finished)

    def is_valid(self):
        """Is variant text valid."""
        return self._is_valid

    def has_value_changed(self):
        """Value of variant has changed."""
        return self._has_value_changed

    def _set_state_property(self, state):
        current_value = self.property("state")
        if current_value != state:
            self.setProperty("state", state)
            self.style().polish(self)

    def set_multiselection_text(self, text):
        """Change text of multiselection."""
        self._multiselection_text = text

    def confirm_value(self):
        self._origin_value = copy.deepcopy(self._current_value)
        self._has_value_changed = False

    def _set_is_valid(self, valid):
        if valid == self._is_valid:
            return
        self._is_valid = valid
        state = ""
        if not valid:
            state = "invalid"
        self._set_state_property(state)

    def _on_text_change(self):
        if self._ignore_value_change:
            return

        is_valid = bool(self._compiled_name_pattern.match(self.text()))
        self._set_is_valid(is_valid)

        self._current_value = [self.text()]
        self._has_value_changed = self._current_value != self._origin_value
        if self._has_value_changed:
            self._commit_timer.start()
        else:
            self._commit_timer.stop()

        self.value_changed.emit()

    def _on_editing_finished(self):
        self._commit_timer.stop()
        if self._has_value_changed:
            self.value_committed.emit()

    def reset_to_origin(self):
        """Set origin value of selected instances."""
        self.set_value(self._origin_value)

    def get_value(self):
        """Get current value.

        Origin value returned if didn't change.
        """
        return copy.deepcopy(self._current_value)

    def set_value(self, variants=None):
        """Set value of currently selected instances."""
        if variants is None:
            variants = []

        self._commit_timer.stop()
        self._ignore_value_change = True

        self._has_value_changed = False

        self._origin_value = list(variants)
        self._current_value = list(variants)

        self.setPlaceholderText("")
        if not variants:
            self.setText("")

        elif len(variants) == 1:
            # Don't reset text if is same to keep cursor position, value
            #   may be committed while user is still typing.
            if self.text() != self._current_value[0]:
                self.setText(self._current_value[0])

        else:
            multiselection_text = self._multiselection_text
            if multiselection_text is None:
                multiselection_text = "|".join(variants)
            self.setText("")
            self.setPlaceholderText(multiselection_text)

        self._ignore_value_change = False


class ContextLabel(QtWidgets.QLabel):
    """Label of folder or task, highlighted when not the current context."""

    def set_overridden(self, overridden: bool, tooltip: str = "") -> None:
        set_style_property(self, "overridden", "1" if overridden else "")
        self.setToolTip(tooltip)


class GlobalAttrsWidget(QtWidgets.QWidget):
    """Identity and context of selected instances.

    Shows product name of selected instances as a title and gives ability
    to modify their variant, folder and task. Product name is or may be
    affected by context. Changes are applied to instances automatically
    once they are complete and valid:
    - variant when editing is finished (Enter or focus out) or after
        1 second since last change,
    - folder when folder dialog is accepted,
    - task when different task is selected.

    Changes that would result in invalid context (e.g. folder without
    the currently selected task) are kept pending until fixed. Pending
    changes are discarded when selection of instances changes.

    ┌─────────────────────────────────────────────────┐
    │ <icon> Product name  [base type]                 │
    │ ─────────────────────────────────────────────── │
    │ ┌───────────┐ Variant   [ input               ] │
    │ │ Thumbnail │ Folder    [ folder dialog       ] │
    │ └───────────┘ Task      [ combobox            ] │
    └─────────────────────────────────────────────────┘
    """
    multiselection_text = "Multiple values"
    unknown_value = "N/A"
    icon_size = 20

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        self._controller: AbstractPublisherFrontend = controller
        self._current_instances_by_id: dict[str, "InstanceItem"] = {}
        self._invalid_task_item_ids: set[str] = set()
        self._ignore_task_change: bool = False
        self._context_selected: bool = False
        self._convertors_selected: bool = False

        title_widget = QtWidgets.QWidget(self)
        icon_label = QtWidgets.QLabel(title_widget)
        icon_label.setFixedSize(self.icon_size, self.icon_size)
        title_label = AYLabel(
            parent=title_widget,
            bold=True,
            rel_text_size=3,
            elide_mode=QtCore.Qt.ElideRight,
        )
        type_label = AYLabel(
            parent=title_widget,
            variant=AYLabel.Variants.Entity_Label,
            rel_text_size=-1,
        )

        title_layout = QtWidgets.QHBoxLayout(title_widget)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)
        title_layout.addWidget(icon_label, 0)
        title_layout.addWidget(title_label, 0)
        title_layout.addWidget(type_label, 0)
        title_layout.addStretch(1)

        hint_label = AYLabel(parent=self, dim=True)

        fields_widget = QtWidgets.QWidget(self)
        variant_input = VariantInputWidget(fields_widget)
        folder_value_widget = FoldersFields(controller, fields_widget)
        task_value_widget = TasksCombobox(controller, fields_widget)

        variant_input.set_multiselection_text(self.multiselection_text)
        folder_value_widget.set_multiselection_text(self.multiselection_text)
        task_value_widget.set_multiselection_text(self.multiselection_text)

        variant_input.set_value()
        folder_value_widget.set_selected_items()
        task_value_widget.set_selected_items()

        separator_widget = QtWidgets.QWidget(self)
        separator_widget.setObjectName("Separator")
        separator_widget.setFixedHeight(1)

        fields_layout = QtWidgets.QGridLayout(fields_widget)
        fields_layout.setContentsMargins(0, 0, 0, 0)
        fields_layout.setHorizontalSpacing(12)
        fields_layout.setVerticalSpacing(6)
        folder_label = ContextLabel("Folder", fields_widget)
        task_label = ContextLabel("Task", fields_widget)
        for row, (field_label, widget) in enumerate((
            (QtWidgets.QLabel("Variant", fields_widget), variant_input),
            (folder_label, folder_value_widget),
            (task_label, task_value_widget),
        )):
            set_style_property(field_label, "dim", "1")
            fields_layout.addWidget(field_label, row, 0)
            fields_layout.addWidget(widget, row, 1)
        fields_layout.setColumnStretch(1, 1)

        # Thumbnail is as high as the fields next to it
        body_layout = QtWidgets.QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(16)
        body_layout.addWidget(fields_widget, 1)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(8)
        main_layout.addWidget(title_widget, 0)
        main_layout.addWidget(hint_label, 0)
        main_layout.addWidget(separator_widget, 0)
        main_layout.addLayout(body_layout, 0)
        main_layout.addStretch(1)

        variant_input.value_committed.connect(self._on_variant_commit)
        folder_value_widget.value_changed.connect(self._on_folder_change)
        task_value_widget.value_changed.connect(self._on_task_change)

        controller.register_event_callback(
            "create.context.value.changed",
            self._on_instance_value_change
        )

        self._body_layout = body_layout
        self._icon_label = icon_label
        self._title_label = title_label
        self._type_label = type_label
        self._hint_label = hint_label
        self._separator_widget = separator_widget
        self._fields_widget = fields_widget

        self.variant_input = variant_input
        self._folder_label = folder_label
        self._task_label = task_label
        self.folder_value_widget = folder_value_widget
        self.task_value_widget = task_value_widget

    def set_thumbnail_widget(self, widget: QtWidgets.QWidget) -> None:
        """Show thumbnail widget on the left side of the fields."""
        self._body_layout.insertWidget(0, widget, 0, QtCore.Qt.AlignLeft)

    def _apply_changes(self):
        """Apply changes to selected instances."""

        variant_value = None
        folder_path = None
        task_name = None
        if self.variant_input.has_value_changed():
            variant_value = next(iter(
                self.variant_input.get_value()
            ))

        if self.folder_value_widget.has_value_changed():
            folder_path = next(iter(
                self.folder_value_widget.get_selected_items()
            ))

        if self.task_value_widget.has_value_changed():
            task_name = next(iter(
                self.task_value_widget.get_selected_items()
            ))

        product_names = set()
        invalid_tasks = False
        template_errors = set()
        folder_paths = []
        changes_by_id = {}
        for item in self._current_instances_by_id.values():
            # Ignore instances that have promised context
            if item.has_promised_context:
                continue

            instance_changes = {}
            new_variant_value = item.variant
            new_folder_path = item.folder_path
            new_task_name = item.task_name
            if variant_value is not None:
                instance_changes["variant"] = variant_value
                new_variant_value = variant_value

            if folder_path is not None:
                instance_changes["folderPath"] = folder_path
                new_folder_path = folder_path

            if task_name is not None:
                instance_changes["task"] = task_name or None
                new_task_name = task_name or None

            folder_paths.append(new_folder_path)
            try:
                new_product_name = self._controller.get_product_name(
                    item.creator_identifier,
                    item.product_type,
                    new_variant_value,
                    new_folder_path,
                    new_task_name,
                    item.id,
                )
                self._invalid_task_item_ids.discard(item.id)

            except TaskNotSetError:
                self._invalid_task_item_ids.add(item.id)
                invalid_tasks = True
                product_names.add(item.product_name)
                continue

            except TemplateUnsolved as exc:
                template_errors.add(str(exc))
                product_names.add(item.product_name)
                continue

            product_names.add(new_product_name)
            if item.product_name != new_product_name:
                instance_changes["productName"] = new_product_name

            if instance_changes:
                changes_by_id[item.id] = instance_changes

        if invalid_tasks:
            self.task_value_widget.set_invalid_empty_task()

        self._update_title(product_names)

        if variant_value is not None:
            self.variant_input.confirm_value()

        if folder_path is not None:
            self.folder_value_widget.confirm_value()

        if task_name is not None:
            self.task_value_widget.confirm_value(folder_paths)

        self._controller.set_instances_context_info(changes_by_id)
        self._refresh_items()
        self._update_context_labels()

        if template_errors:
            self._refresh_content()
            for template_error in sorted(template_errors):
                self._controller.emit_card_message(
                    template_error, CardMessageTypes.error
                )

    def _has_pending_changes(self) -> bool:
        return (
            self.variant_input.has_value_changed()
            or self.folder_value_widget.has_value_changed()
            or self.task_value_widget.has_value_changed()
        )

    def _is_valid(self) -> bool:
        return (
            self.variant_input.is_valid()
            and self.folder_value_widget.is_valid()
            and self.task_value_widget.is_valid()
        )

    def _try_apply_changes(self):
        """Apply pending changes if all values are valid.

        Invalid changes are kept pending so user can fix them.
        """
        if self._has_pending_changes() and self._is_valid():
            self._apply_changes()

    def _on_variant_commit(self):
        self._try_apply_changes()

    def _on_folder_change(self):
        folder_paths = self.folder_value_widget.get_selected_items()
        # Updating tasks may trigger task change before task widget
        #   validation is finished, apply changes after it.
        self._ignore_task_change = True
        try:
            self.task_value_widget.set_folder_paths(folder_paths)
        finally:
            self._ignore_task_change = False
        self._try_apply_changes()

    def _on_task_change(self):
        if self._ignore_task_change:
            return
        self._try_apply_changes()

    def set_current_instances(
        self,
        instances,
        context_selected: bool = False,
        convertors_selected: bool = False,
    ):
        """Set currently selected instances.

        Args:
            instances (List[InstanceItem]): List of selected instances.
                Empty instances tells that nothing or context is selected.
            context_selected (bool): Publish context is selected.
            convertors_selected (bool): Legacy convertor items are selected.

        """
        self._current_instances_by_id = {
            instance.id: instance
            for instance in instances
        }
        self._context_selected = context_selected
        self._convertors_selected = convertors_selected
        self._invalid_task_item_ids = set()
        self._refresh_content()

    def _refresh_items(self):
        instance_ids = set(self._current_instances_by_id.keys())
        self._current_instances_by_id = (
            self._controller.get_instance_items_by_id(instance_ids)
        )

    def _refresh_content(self):
        folder_paths = set()
        variants = set()
        product_names = set()

        editable = True
        if len(self._current_instances_by_id) == 0:
            editable = False

        folder_task_combinations = []
        context_editable = None
        invalid_tasks = False
        for item in self._current_instances_by_id.values():
            if not item.has_promised_context:
                context_editable = True
            elif context_editable is None:
                context_editable = False
                if item.id in self._invalid_task_item_ids:
                    invalid_tasks = True

            # NOTE I'm not sure how this can even happen?
            if item.creator_identifier is None:
                editable = False

            variants.add(item.variant or self.unknown_value)
            folder_path = item.folder_path or self.unknown_value
            task_name = item.task_name or ""
            folder_paths.add(folder_path)
            folder_task_combinations.append((folder_path, task_name))
            product_names.add(item.product_name or self.unknown_value)

        if not editable:
            context_editable = False
        elif context_editable is None:
            context_editable = True

        self.variant_input.set_value(variants)

        # Set context of folder widget
        self.folder_value_widget.set_selected_items(folder_paths)
        # Set context of task widget
        self.task_value_widget.set_selected_items(folder_task_combinations)
        self._update_title(product_names)

        self.variant_input.setEnabled(editable)
        self.folder_value_widget.setEnabled(context_editable)
        self.task_value_widget.setEnabled(context_editable)

        if invalid_tasks:
            self.task_value_widget.set_invalid_empty_task()

        if not editable:
            folder_tooltip = "Select instances to change folder path."
            task_tooltip = "Select instances to change task name."
        elif not context_editable:
            folder_tooltip = "Folder path is defined by Create plugin."
            task_tooltip = "Task is defined by Create plugin."
        else:
            folder_tooltip = "Change folder path of selected instances."
            task_tooltip = "Change task of selected instances."

        self.folder_value_widget.setToolTip(folder_tooltip)
        self.task_value_widget.setToolTip(task_tooltip)
        self._update_context_labels()

    def _update_context_labels(self) -> None:
        """Highlight folder and task that differ from the current context.

        Only hosts with a current context have something to compare to,
        e.g. Tray Publisher has no current folder.
        """
        items = self._current_instances_by_id.values()
        current_folder_path = None
        if items:
            current_folder_path = self._controller.get_current_folder_path()

        folder_overridden = task_overridden = False
        folder_tooltip = task_tooltip = ""
        if current_folder_path:
            current_task_name = self._controller.get_current_task_name() or ""
            folder_overridden = any(
                item.folder_path != current_folder_path for item in items
            )
            task_overridden = any(
                (item.task_name or "") != current_task_name for item in items
            )
            if folder_overridden:
                folder_tooltip = (
                    f"Differs from the current folder: {current_folder_path}"
                )
            if task_overridden:
                task_tooltip = (
                    "Differs from the current task:"
                    f" {current_task_name or '< none >'}"
                )

        self._folder_label.set_overridden(folder_overridden, folder_tooltip)
        self._task_label.set_overridden(task_overridden, task_tooltip)

    def _update_title(self, product_names: set[str]) -> None:
        items = list(self._current_instances_by_id.values())
        count = len(items)
        hint = ""
        type_text = ""
        tooltip = ""
        icon_pix = None
        if count == 0:
            if self._context_selected:
                title = "Context"
                hint = "Options that apply to the whole publish."
                icon_pix = self._get_symbol_pixmap("description")
            elif self._convertors_selected:
                title = "Outdated products"
                icon_pix = self._get_symbol_pixmap("update")
            else:
                title = "No product selected"
                hint = "Select a product to see its publish options."

        else:
            sorted_names = sorted(product_names)
            if count == 1 and sorted_names:
                title = sorted_names[0]
            else:
                title = f"{count} products"
                tooltip = "\n".join(sorted_names)
            if self._context_selected:
                product_label = "product" if count == 1 else "products"
                title = f"Context and {count} {product_label}"

            base_types = sorted({
                item.product_base_type or self.unknown_value
                for item in items
            })
            if len(base_types) > 3:
                type_text = f"{len(base_types)} types"
            else:
                type_text = ", ".join(base_types)

            identifiers = {item.creator_identifier for item in items}
            if len(identifiers) == 1:
                icon_def = self._controller.get_creator_icon(
                    next(iter(identifiers))
                )
                icon_pix = get_creator_qt_icon(icon_def).pixmap(
                    self.icon_size * 2, self.icon_size * 2
                )
            else:
                icon_pix = self._get_symbol_pixmap("stacks")

        self._title_label.setText(title)
        self._title_label.setToolTip(tooltip)
        self._type_label.setText(type_text)
        self._type_label.setVisible(bool(type_text))
        self._hint_label.setText(hint)
        self._hint_label.setVisible(bool(hint))
        self._separator_widget.setVisible(count > 0)
        self._fields_widget.setVisible(count > 0)

        if icon_pix is None or icon_pix.isNull():
            self._icon_label.setVisible(False)
            return
        ratio = self.devicePixelRatioF()
        size = int(self.icon_size * ratio)
        icon_pix = icon_pix.scaled(
            size,
            size,
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation,
        )
        icon_pix.setDevicePixelRatio(ratio)
        self._icon_label.setPixmap(icon_pix)
        self._icon_label.setVisible(True)

    def _get_symbol_pixmap(self, icon_name: str) -> QtGui.QPixmap:
        color = get_ayon_style().model.palette()[
            "--md-sys-color-on-surface-variant-dark"
        ]
        return get_icon(icon_name, color=color).pixmap(
            self.icon_size * 2, self.icon_size * 2
        )

    def _on_instance_value_change(self, event):
        if not self._current_instances_by_id:
            return

        changed = False
        for instance_id, changes in event["instance_changes"].items():
            if instance_id not in self._current_instances_by_id:
                continue

            for key in (
                "folderPath",
                "task",
                "variant",
                "productType",
                "productName",
            ):
                if key in changes:
                    changed = True
                    break
            if changed:
                break

        if changed:
            self._refresh_items()
            self._refresh_content()
