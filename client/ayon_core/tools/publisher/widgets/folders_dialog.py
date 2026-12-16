from __future__ import annotations

import typing
from typing import Any, Callable

from qtpy import QtWidgets

from ayon_core.lib.events import QueuedEventSystem
from ayon_core.tools.utils import (
    FoldersWidget,
    FoldersFiltersWidget,
    GoToCurrentButton,
)
from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models import FolderItem, FolderTypeItem


class FoldersDialogController:
    def __init__(self, controller: AbstractPublisherFrontend):
        self.event_system = QueuedEventSystem()
        self._controller: AbstractPublisherFrontend = controller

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

    def get_folder_items(
        self, project_name: str, sender: str | None = None
    ) -> dict[str, FolderItem]:
        return self._controller.get_folder_items(project_name, sender)

    def get_folder_type_items(
        self, project_name: str, sender: str | None = None
    ) -> list[FolderTypeItem]:
        return self._controller.get_folder_type_items(
            project_name, sender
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

    def set_selected_folder(self, folder_id: str) -> None:
        pass


class FoldersDialog(QtWidgets.QDialog):
    """Dialog to select folder for a context of instance."""

    def __init__(
        self,
        controller: AbstractPublisherFrontend,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Select folder")

        filters_widget = FoldersFiltersWidget(self)

        current_context_btn = GoToCurrentButton(self)
        current_context_btn.setToolTip("Go to current context")
        current_context_btn.setVisible(False)

        header_layout = QtWidgets.QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(5)
        header_layout.addWidget(filters_widget, 1)
        header_layout.addWidget(current_context_btn, 0)

        folders_controller = FoldersDialogController(controller)
        folders_widget = FoldersWidget(folders_controller, self)

        ok_btn = QtWidgets.QPushButton("OK", self)
        cancel_btn = QtWidgets.QPushButton("Cancel", self)

        btns_layout = QtWidgets.QHBoxLayout()
        btns_layout.setContentsMargins(0, 0, 0, 0)
        btns_layout.setSpacing(6)
        btns_layout.addStretch(1)
        btns_layout.addWidget(ok_btn)
        btns_layout.addWidget(cancel_btn)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(11, 11, 11, 11)
        layout.setSpacing(5)
        layout.addLayout(header_layout, 0)
        layout.addWidget(folders_widget, 1)
        layout.addLayout(btns_layout, 0)

        controller.register_event_callback(
            "controller.reset.finished", self._on_controller_reset
        )

        folders_widget.double_clicked.connect(self._on_ok_clicked)
        folders_widget.refreshed.connect(self._on_folders_refresh)
        filters_widget.text_changed.connect(self._on_filter_change)
        filters_widget.my_tasks_changed.connect(self._on_my_tasks_change)
        current_context_btn.clicked.connect(self._on_current_context_click)
        ok_btn.clicked.connect(self._on_ok_clicked)
        cancel_btn.clicked.connect(self._on_cancel_clicked)

        self._controller = controller
        self._filters_widget = filters_widget
        self._current_context_btn = current_context_btn
        self._ok_btn = ok_btn
        self._cancel_btn = cancel_btn

        self._folders_widget = folders_widget

        self._selected_folder_path: str | None = None
        # Folder paths to select once folders are loaded
        self._expected_folder_paths: list[str] | None = None
        # Soft refresh is enabled
        # - reset will happen at all cost if soft reset is enabled
        # - adds ability to call reset on multiple places without repeating
        self._soft_reset_enabled: bool = True

        self._first_show: bool = True
        self._default_height = 500

        self._project_name: str | None = None

    def showEvent(self, event):
        """Refresh folders widget on show."""
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            self._on_first_show()
        # Refresh on show
        self.reset(False)

    def reset(self, force: bool = True) -> None:
        """Reset widget."""
        if not force and not self._soft_reset_enabled:
            return

        self._project_name = self._controller.get_current_project_name()
        if self._soft_reset_enabled:
            self._soft_reset_enabled = False

        self._folders_widget.set_project_name(self._project_name)
        self._on_my_tasks_change(self._filters_widget.is_my_tasks_checked())
        self._update_current_context_btn()

    def get_selected_folder_path(self) -> str | None:
        """Get selected folder path."""
        return self._selected_folder_path

    def set_selected_folders(self, folder_paths: set[str]) -> None:
        """Change preselected folder before showing the dialog.

        This also resets model and clean filter.
        """
        self.reset(False)
        self._filters_widget.set_text("")
        self._filters_widget.set_my_tasks_checked(False)
        self._set_expected_folder_paths(folder_paths)

    def _on_first_show(self) -> None:
        center = self.rect().center()
        size = self.size()
        size.setHeight(self._default_height)

        self.resize(size)
        new_pos = self.mapToGlobal(center)
        new_pos.setX(new_pos.x() - int(self.width() / 2))
        new_pos.setY(new_pos.y() - int(self.height() / 2))
        self.move(new_pos)

    def _on_controller_reset(self) -> None:
        # Change reset enabled so model is reset on show event
        self._soft_reset_enabled = True

    def _on_filter_change(self, text: str) -> None:
        """Trigger change of filter of folders."""
        self._folders_widget.set_name_filter(text)

    def _on_cancel_clicked(self) -> None:
        self.done(0)

    def _on_ok_clicked(self) -> None:
        self._selected_folder_path = (
            self._folders_widget.get_selected_folder_path()
        )
        self.done(1)

    def _update_current_context_btn(self) -> None:
        # Hide button if there is no current context folder
        folder_path = self._controller.get_current_folder_path()
        self._current_context_btn.setVisible(bool(folder_path))

    def _on_current_context_click(self) -> None:
        folder_path = self._controller.get_current_folder_path()
        if folder_path:
            self._set_expected_folder_paths([folder_path])

    def _set_expected_folder_paths(
        self, folder_paths: typing.Iterable[str]
    ) -> None:
        """Select first of folder paths that is available.

        Folder paths are resolved from folders loaded by folders widget,
        without querying server. While folders widget is refreshing the
        selection waits for 'refreshed' signal.

        Args:
            folder_paths (Iterable[str]): Folder paths.

        """
        self._expected_folder_paths = list(folder_paths)
        if not self._folders_widget.is_refreshing:
            self._apply_expected_folder_paths()

    def _apply_expected_folder_paths(self) -> None:
        folder_paths = self._expected_folder_paths
        self._expected_folder_paths = None
        if not folder_paths:
            return
        for folder_path in folder_paths:
            folder_id = self._folders_widget.get_folder_id_by_path(
                folder_path
            )
            if folder_id and self._folders_widget.set_selected_folder(
                folder_id
            ):
                return

    def _on_folders_refresh(self) -> None:
        self._apply_expected_folder_paths()

    def _on_my_tasks_change(self, enabled: bool) -> None:
        folder_ids = None
        if enabled:
            entity_ids = self._controller.get_my_tasks_entity_ids(
                self._project_name
            )
            folder_ids = entity_ids["folder_ids"]
        self._folders_widget.set_folder_ids_filter(folder_ids)
