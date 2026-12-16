from __future__ import annotations

import typing
from dataclasses import dataclass
from typing import Any, Callable

from qtpy import QtWidgets, QtCore

from ayon_core.lib.events import QueuedEventSystem

from ayon_core.tools.common_models import HierarchyExpectedSelection
from ayon_core.tools.utils import (
    FoldersWidget,
    TasksWidget,
    FoldersFiltersWidget,
    GoToCurrentButton,
)
from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.ui.variants import QTreeViewVariants

from .widgets import SectionWidget

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models import (
        FolderTypeItem,
        TaskTypeItem,
        FolderItem,
        TaskItem,
    )
    from ayon_core.tools.common_models.settings import TaskSortMode


@dataclass
class _ExpectedContext:
    """Folder and task to select once folders are loaded.

    Folder is defined by id or by path, path is resolved to id using
    loaded folders.
    """
    project_name: str | None
    folder_id: str | None
    folder_path: str | None
    task_name: str | None


class CreateSelectionModel(object):
    """Model handling selection changes.

    Triggering events:
    - "selection.project.changed"
    - "selection.folder.changed"
    - "selection.task.changed"
    """

    event_source = "publisher.create.selection.model"

    def __init__(self, controller: CreateHierarchyController) -> None:
        self._controller: CreateHierarchyController = controller

        self._project_name = None
        self._folder_id = None
        self._task_name = None
        self._task_id = None

    def get_selected_project_name(self):
        return self._project_name

    def set_selected_project(self, project_name: str | None) -> None:
        if project_name == self._project_name:
            return

        self._project_name = project_name
        self._controller.emit_event(
            "selection.project.changed",
            {"project_name": project_name},
            self.event_source
        )

    def get_selected_folder_id(self) -> str | None:
        return self._folder_id

    def set_selected_folder(self, folder_id: str | None) -> None:
        if folder_id == self._folder_id:
            return

        self._folder_id = folder_id
        self._controller.emit_event(
            "selection.folder.changed",
            {
                "project_name": self._project_name,
                "folder_id": folder_id,
            },
            self.event_source
        )

    def get_selected_task_name(self) -> str | None:
        return self._task_name

    def get_selected_task_id(self) -> str | None:
        return self._task_id

    def set_selected_task(
        self, task_id: str, task_name: str
    ) -> None:
        if task_id == self._task_id:
            return

        self._task_name = task_name
        self._task_id = task_id
        self._controller.emit_event(
            "selection.task.changed",
            {
                "project_name": self._project_name,
                "folder_id": self._folder_id,
                "task_name": task_name,
                "task_id": task_id,
            },
            self.event_source
        )


class CreateHierarchyController:
    """Controller for hierarchy widgets.

    Helper for handling hierarchy widgets in create tab. It handles selection
    of folder and task to properly propagate it to other widgets.

    At the same time handles expected selection so can pre-select folder and
    task based on current context.

    Args:
        controller (PublisherController): Publisher controller.

    """
    def __init__(self, controller: AbstractPublisherFrontend) -> None:
        self._event_system = QueuedEventSystem()
        self._controller: AbstractPublisherFrontend = controller
        self._selection_model = CreateSelectionModel(self)
        self._expected_selection = HierarchyExpectedSelection(
            self, handle_project=False
        )

    # Events system
    @property
    def event_system(self) -> QueuedEventSystem:
        return self._event_system

    def emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> None:
        """Use implemented event system to trigger event."""

        if data is None:
            data = {}
        self.event_system.emit(topic, data, source)

    def register_event_callback(self, topic: str, callback: Callable) -> None:
        self.event_system.add_callback(topic, callback)

    def get_project_name(self) -> str | None:
        return self._controller.get_current_project_name()

    def get_task_sorting_mode(self, project_name: str | None) -> TaskSortMode:
        return self._controller.get_task_sorting_mode(project_name)

    def get_folder_items(
        self, project_name: str, sender: str | None = None
    ) -> dict[str, FolderItem]:
        return self._controller.get_folder_items(project_name, sender)

    def get_task_items(
        self, project_name: str, folder_id: str, sender: str | None = None
    ) -> list[TaskItem]:
        return self._controller.get_task_items(
            project_name, folder_id, sender
        )

    def get_thumbnail_paths(
        self,
        project_name: str,
        entity_type: str,
        entity_ids: set[str],
        use_server_fallback: bool = True,
    ) -> dict[str, str | None]:
        return self._controller.get_thumbnail_paths(
            project_name, entity_type, entity_ids, use_server_fallback
        )

    def get_folder_type_items(
        self, project_name: str, sender: str | None = None
    ) -> list[FolderTypeItem]:
        return self._controller.get_folder_type_items(
            project_name, sender
        )

    def get_task_type_items(
        self, project_name: str, sender: str | None = None
    ) -> list[TaskTypeItem]:
        return self._controller.get_task_type_items(
            project_name, sender
        )

    # Selection model
    def set_selected_project(
        self, project_name: str
    ):
        self._selection_model.set_selected_project(project_name)

    def set_selected_folder(self, folder_id: str | None) -> None:
        self._selection_model.set_selected_folder(folder_id)

    def set_selected_task(self, task_id: str, task_name: str) -> None:
        self._selection_model.set_selected_task(task_id, task_name)

    # Expected selection
    def get_expected_selection_data(self) -> dict[str, Any]:
        return self._expected_selection.get_expected_selection_data()

    def set_expected_selection(
        self,
        project_name: str,
        folder_id: str | None,
        task_name: str | None,
    ) -> None:
        self._expected_selection.set_expected_selection(
            project_name, folder_id, task_name
        )

    def expected_folder_selected(self, folder_id: str) -> bool:
        return self._expected_selection.expected_folder_selected(folder_id)

    def expected_task_selected(self, folder_id: str, task_name: str) -> bool:
        return self._expected_selection.expected_task_selected(
            folder_id, task_name
        )


class CreateContextWidget(QtWidgets.QWidget):
    folder_changed = QtCore.Signal()
    task_changed = QtCore.Signal()

    def __init__(
        self,
        controller: AbstractPublisherFrontend,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(parent)

        self._controller: AbstractPublisherFrontend = controller
        self._enabled: bool = True
        self._last_project_name: str | None = None
        self._last_folder_id: str | None = None
        self._last_selected_task_name: str | None = None
        self._expected_context: _ExpectedContext | None = None

        headers_widget = QtWidgets.QWidget(self)
        # Same height as titles next to it so lists below are aligned
        headers_widget.setFixedHeight(SectionWidget.title_height)

        filters_widget = FoldersFiltersWidget(headers_widget)

        current_context_btn = GoToCurrentButton(headers_widget)
        current_context_btn.setToolTip("Go to current context")
        current_context_btn.setVisible(False)

        headers_layout = QtWidgets.QHBoxLayout(headers_widget)
        headers_layout.setContentsMargins(0, 0, 0, 0)
        headers_layout.setSpacing(4)
        headers_layout.addWidget(filters_widget, 1)
        headers_layout.addWidget(current_context_btn, 0)

        hierarchy_controller = CreateHierarchyController(controller)

        folders_widget = FoldersWidget(
            hierarchy_controller,
            self,
            handle_expected_selection=True,
            view_variant=QTreeViewVariants.Dark_Header,
        )

        tasks_widget = TasksWidget(
            hierarchy_controller,
            self,
            handle_expected_selection=True,
            view_variant=QTreeViewVariants.Dark_Header,
        )

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(headers_widget, 0)
        main_layout.addSpacing(8)
        main_layout.addWidget(folders_widget, 2)
        main_layout.addWidget(tasks_widget, 1)

        folders_widget.selection_changed.connect(self._on_folder_change)
        folders_widget.refreshed.connect(self._on_folders_refresh)
        tasks_widget.selection_changed.connect(self._on_task_change)
        current_context_btn.clicked.connect(self._on_current_context_click)
        filters_widget.text_changed.connect(self._on_folder_filter_change)
        filters_widget.my_tasks_changed.connect(self._on_my_tasks_change)

        self._filters_widget = filters_widget
        self._current_context_btn = current_context_btn
        self._folders_widget = folders_widget
        self._tasks_widget = tasks_widget
        self._hierarchy_controller = hierarchy_controller

    def get_selected_folder_id(self) -> str | None:
        return self._folders_widget.get_selected_folder_id()

    def get_selected_folder_path(self) -> str | None:
        return self._folders_widget.get_selected_folder_path()

    def get_selected_task_name(self) -> str | None:
        return self._tasks_widget.get_selected_task_name()

    def get_selected_task_type(self) -> str | None:
        return self._tasks_widget.get_selected_task_type()

    def update_current_context_btn(self) -> None:
        # Hide set current folder if there is no one
        folder_path = self._controller.get_current_folder_path()
        self._current_context_btn.setVisible(bool(folder_path))

    def set_selected_context(
        self, folder_path: str | None, task_name: str | None
    ) -> None:
        """Select folder and task.

        Folder is found by path in loaded folders, the selection is
        applied once folders widget finished refreshing.

        Args:
            folder_path (str | None): Folder path.
            task_name (str | None): Task name.

        """
        self._set_expected_context(
            self._controller.get_current_project_name(),
            task_name,
            folder_path=folder_path,
        )

    def is_enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        if enabled is self._enabled:
            return

        self.setEnabled(enabled)
        self._enabled = enabled

        if not enabled:
            self._last_folder_id = self.get_selected_folder_id()
            self._folders_widget.set_selected_folder(None)
            last_selected_task_name = self.get_selected_task_name()
            if last_selected_task_name:
                self._last_selected_task_name = last_selected_task_name
            self._clear_selection()

        elif self._last_selected_task_name is not None:
            self._set_expected_context(
                self._last_project_name,
                self._last_selected_task_name,
                folder_id=self._last_folder_id,
            )

    def refresh(self) -> None:
        self._last_project_name = self._controller.get_current_project_name()
        folder_id = self._last_folder_id
        folder_path = None
        task_name = self._last_selected_task_name
        if folder_id is None:
            folder_path = self._controller.get_current_folder_path()
            task_name = self._controller.get_current_task_name()
        self._hierarchy_controller.set_selected_project(
            self._last_project_name
        )
        self._folders_widget.set_project_name(self._last_project_name)
        self._set_expected_context(
            self._last_project_name,
            task_name,
            folder_id=folder_id,
            folder_path=folder_path,
        )
        # Update my tasks
        self._on_my_tasks_change(
            self._filters_widget.is_my_tasks_checked()
        )

    def _clear_selection(self) -> None:
        self._folders_widget.set_selected_folder(None)

    def _on_folder_change(self) -> None:
        self.folder_changed.emit()

    def _on_task_change(self) -> None:
        self.task_changed.emit()

    def _on_current_context_click(self) -> None:
        self._set_expected_context(
            self._last_project_name,
            self._controller.get_current_task_name(),
            folder_path=self._controller.get_current_folder_path(),
        )

    def _set_expected_context(
        self,
        project_name: str | None,
        task_name: str | None,
        folder_id: str | None = None,
        folder_path: str | None = None,
    ) -> None:
        """Set folder and task to select.

        Folder path is resolved to folder id from folders loaded by
        folders widget, without querying server. While folders widget is
        refreshing the selection waits for 'refreshed' signal, last
        request wins.

        Args:
            project_name (str | None): Project name.
            task_name (str | None): Task name.
            folder_id (str | None): Folder id, has priority over path.
            folder_path (str | None): Folder path.

        """
        self._expected_context = _ExpectedContext(
            project_name=project_name,
            folder_id=folder_id,
            folder_path=folder_path,
            task_name=task_name,
        )
        if not self._folders_widget.is_refreshing:
            self._apply_expected_context()

    def _apply_expected_context(self) -> None:
        context, self._expected_context = self._expected_context, None
        if context is None:
            return
        folder_id = context.folder_id
        if folder_id is None:
            folder_id = self._folders_widget.get_folder_id_by_path(
                context.folder_path
            )
        self._hierarchy_controller.set_expected_selection(
            context.project_name, folder_id, context.task_name
        )

    def _on_folders_refresh(self) -> None:
        self._apply_expected_context()

    def _on_folder_filter_change(self, text: str) -> None:
        self._folders_widget.set_name_filter(text)

    def _on_my_tasks_change(self, enabled: bool) -> None:
        folder_ids = None
        task_ids = None
        if enabled:
            entity_ids = self._controller.get_my_tasks_entity_ids(
                self._last_project_name
            )
            folder_ids = entity_ids["folder_ids"]
            task_ids = entity_ids["task_ids"]
        self._folders_widget.set_folder_ids_filter(folder_ids)
        self._tasks_widget.set_task_ids_filter(task_ids)
