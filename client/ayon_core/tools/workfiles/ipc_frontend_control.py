from __future__ import annotations

import typing
from typing import Any, Callable

from qtpy import QtCore

from ayon_core.host.interfaces import WorkfileInfo

from ayon_core.lib.events import QueuedEventSystem
from ayon_core.ipc_communication import WaitCallback
from ayon_core.tools.ipc_utils.utils import execute_in_main_thread

from .abstract import AbstractWorkfilesFrontend
from .widgets import WorkfilesToolWindow

if typing.TYPE_CHECKING:
    from ayon_core.host import PublishedWorkfileInfo
    from ayon_core.ipc_communication import RequestMessage
    from ayon_core.tools.ipc_utils.utils import CommunicationInfo
    from ayon_core.tools.common_models import (
        FolderItem,
        TaskItem,
        FolderTypeItem,
        TaskTypeItem,
        UserItem,
        TaskSortMode,
    )
    from ayon_core.tools.workfiles.abstract import (
        WorkareaFilepathResult,
        PublishedWorkfileWrap,
        ActionSelectionData,
        ActionItem,
    )


class WorkerTask(QtCore.QObject, QtCore.QRunnable):
    def __init__(self, func, *args, **kwargs):
        QtCore.QObject.__init__(self)
        QtCore.QRunnable.__init__(self)
        self.func = func
        self.args = args
        self.kwargs = kwargs

    def run(self):
        self.func(*self.args, **self.kwargs)


class IPCWorkfilesFrontend(AbstractWorkfilesFrontend):
    channel_name = "workfiles"

    def __init__(self, com_info: CommunicationInfo):
        com_info.register_channel_handler(
            self.channel_name, self._handle_request
        )

        self._window = None
        self._event_system = QueuedEventSystem()
        self._com_info: CommunicationInfo = com_info
        self._thread_pool = QtCore.QThreadPool()
        self._thread_pool.setMaxThreadCount(1)

    def _handle_request(self, req: RequestMessage):
        if req.method == "show":
            execute_in_main_thread(self._show_window)

        elif req.method == "emit_event":
            execute_in_main_thread(self.emit_event, **req.params)

    def _show_window(self):
        if self._window is None:
            self._window = WorkfilesToolWindow(controller=self)
            self._window.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint)

        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def _trigger_method(self, method_name: str, **kwargs) -> Any | None:
        self._trigger(method_name, kwargs, False)

    def _trigger_getter(self, method_name: str, **kwargs) -> Any | None:
        return self._trigger(method_name, kwargs, True)

    def _trigger(
        self,
        method_name: str,
        params: dict[str, Any],
        wait: bool,
    ) -> Any | None:
        """Trigger method on backend.

        Args:
            method_name (str): Name of method to trigger.
            params (dict): Parameters for the method.
            wait (bool): Whether to wait for a response.

        Returns:
            Any: Result of the triggered method.

        """
        response_callback = WaitCallback()
        task = WorkerTask(
            self._com_info.send_request,
            self.channel_name,
            method_name,
            params,
            callback=response_callback
        )
        self._thread_pool.start(task)
        if not wait:
            return None

        app = QtCore.QCoreApplication.instance()
        while not response_callback.is_done():
            if not self._com_info.is_parent_process_alive():
                raise RuntimeError(
                    "Parent process has exited"
                    f" while waiting for '{method_name}'"
                )

            app.processEvents(QtCore.QEventLoop.AllEvents, 5)

            response_callback.wait(0.01)

        response = response_callback.response
        if response is None:
            raise RuntimeError(f"No response payload for '{method_name}'")

        if not response.ok:
            raise RuntimeError(
                response.error or f"Request '{method_name}' failed"
            )
        return response.result

    def is_host_valid(self) -> bool:
        """Host is valid for workfiles tool work.

        Returns:
            bool: True if host is valid.

        """
        return self._trigger_getter("is_host_valid")

    def get_current_project_name(self) -> str:
        """Project name from current context of host.

        Returns:
            str: Name of project.

        """
        return self._trigger_getter("get_current_project_name")

    def get_current_context(self) -> dict[str, str | None]:
        """Folder id and task name from current context of host.

        Returns:
            dict[str, str | None]: Context with 'folder_id' and
                'task_name'.

        """
        return self._trigger_getter("get_current_context")

    def is_save_enabled(self) -> bool:
        """Is workfile save enabled.

        Returns:
            bool: True if save is enabled.

        """
        return self._trigger_getter("is_save_enabled")

    def set_save_enabled(self, enabled: bool) -> None:
        """Enable or disabled workfile save.

        Args:
            enabled (bool): Enable save workfile when True.

        """
        self._trigger_method(
            "set_save_enabled",
            enabled=enabled,
        )

    def get_window_subtitle(self) -> str | None:
        """Get window subtitle.

        Returns:
            str | None: Window subtitle.

        """
        return self._trigger_getter("get_window_subtitle")

    def emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None,
        source: str | None,
    ) -> None:
        self._event_system.emit(topic, data, source)

    def register_event_callback(
        self, topic: str, callback: Callable
    ) -> None:
        """Register event callback.

        Listen for events with given topic.

        Args:
            topic (str): Name of topic.
            callback (Callable): Callback that will be called when event
                is triggered.

        """
        self._event_system.add_callback(topic, callback)

    def get_task_sorting_mode(self, project_name: str | None) -> TaskSortMode:
        return self._trigger_getter(
            "get_task_sorting_mode", project_name=project_name
        )

    def get_user_items_by_name(self) -> dict[str, UserItem]:
        """Get user items available on AYON server.

        Returns:
            dict[str, UserItem]: User items by username.

        """
        return self._trigger_getter("get_user_items_by_name")

    def get_folder_type_items(
        self, project_name: str, sender: str | None = None,
    ) -> list[FolderTypeItem]:
        """Folder type items for a project.

        This function may trigger events with topics
        'projects.folder_types.refresh.started' and
        'projects.folder_types.refresh.finished' which will contain 'sender'
        value in data.
        That may help to avoid re-refresh of items in UI elements.

        Args:
            project_name (str): Project name.
            sender (str): Who requested folder type items.

        Returns:
            list[FolderTypeItem]: Folder type information.

        """
        return self._trigger_getter(
            "get_folder_type_items",
            project_name=project_name,
            sender=sender,
        )

    def get_task_type_items(
        self, project_name: str, sender: str | None = None
    ) -> list[TaskTypeItem]:
        """Task type items for a project.

        This function may trigger events with topics
        'projects.task_types.refresh.started' and
        'projects.task_types.refresh.finished' which will contain 'sender'
        value in data.
        That may help to avoid re-refresh of items in UI elements.

        Args:
            project_name (str): Project name.
            sender (str): Who requested task type items.

        Returns:
            list[TaskTypeItem]: Task type information.

        """
        return self._trigger_getter(
            "get_task_type_items",
            project_name=project_name,
            sender=sender,
        )

    # Host information
    def get_workfile_extensions(self) -> list[str]:
        """Each host can define extensions that can be used for workfile.

        Returns:
            list[str]: File extensions that can be used as workfile for
                current host.

        """
        return self._trigger_getter("get_workfile_extensions")

    def get_workfile_save_extensions(self) -> list[str]:
        return self._trigger_getter("get_workfile_save_extensions")

    # Server connection
    def process_server_events(self) -> None:
        self._trigger_method("process_server_events")

    def check_server_available(self) -> bool:
        return self._trigger_getter("check_server_available")

    def get_server_connection_state(self) -> bool | None:
        return self._trigger_getter("get_server_connection_state")

    def get_thumbnail_paths(
        self,
        project_name: str,
        entity_type: str,
        entity_ids: set[str],
        use_server_fallback: bool = True,
    ) -> dict[str, str | None]:
        return self._trigger_getter(
            "get_thumbnail_paths",
            project_name=project_name,
            entity_type=entity_type,
            entity_ids=entity_ids,
            use_server_fallback=use_server_fallback,
        )

    # Workfile actions
    def get_workfile_action_selection(
        self, published: bool, with_workfile: bool = True
    ) -> ActionSelectionData:
        return self._trigger_getter(
            "get_workfile_action_selection",
            published=published,
            with_workfile=with_workfile,
        )

    def get_workfile_action_items(
        self, selection: ActionSelectionData
    ) -> list[ActionItem]:
        return self._trigger_getter(
            "get_workfile_action_items",
            selection=selection,
        )

    def trigger_workfile_action(
        self,
        identifier: str,
        selection: ActionSelectionData,
        data: dict[str, Any] | None,
        form_values: dict[str, Any],
    ) -> None:
        self._trigger_method(
            "trigger_workfile_action",
            identifier=identifier,
            selection=selection,
            data=data,
            form_values=form_values,
        )

    # Selection information
    def get_selected_folder_id(self) -> str | None:
        """Currently selected folder id.

        Returns:
            str | None: Folder id or None if no folder is selected.

        """
        return self._trigger_getter("get_selected_folder_id")

    def set_selected_folder(self, folder_id: str | None) -> None:
        """Change selected folder.

        This deselects currently selected task.

        Args:
            folder_id (str | None): Folder id or None if no folder
                is selected.

        """
        self._trigger_method(
            "set_selected_folder",
            folder_id=folder_id,
        )

    def get_selected_task_id(self) -> str | None:
        """Currently selected task id.

        Returns:
            str | None: Task id or None if no folder is selected.

        """
        return self._trigger_getter("get_selected_task_id")

    def get_selected_task_name(self) -> str | None:
        """Currently selected task name.

        Returns:
            str | None: Task name or None if no folder is selected.

        """
        return self._trigger_getter("get_selected_task_name")

    def set_selected_task(
        self,
        task_id: str | None,
        task_name: str | None,
    ) -> None:
        """Change selected task.

        Args:
            task_id (str | None): Task id or None if no task
                is selected.
            task_name (str | None): Task name or None if no task
                is selected.

        """
        self._trigger_method(
            "set_selected_task",
            task_id=task_id,
            task_name=task_name,
        )

    def get_selected_workfile_path(self) -> str | None:
        """Currently selected workarea workile.

        Returns:
            str | None: Selected workfile path.

        """
        return self._trigger_getter("get_selected_workfile_path")

    def set_selected_workfile_path(
        self,
        rootless_path: str | None,
        path: str | None,
        workfile_entity_id: str | None,
    ):
        """Change selected workfile path.

        Args:
            rootless_path (str | None): Selected workfile rootless path.
            path (str | None): Selected workfile path.
            workfile_entity_id (str | None): Workfile entity id.

        """
        self._trigger_method(
            "set_selected_workfile_path",
            rootless_path=rootless_path,
            path=path,
            workfile_entity_id=workfile_entity_id,
        )

    def get_selected_representation_id(self) -> str | None:
        """Currently selected workfile representation id.

        Returns:
            str | None: Representation id or None if no representation
                is selected.

        """
        return self._trigger_getter("get_selected_representation_id")

    def set_selected_representation_id(
        self, representation_id: str | None
    ) -> None:
        """Change selected representation.

        Args:
            representation_id (str | None): Selected workfile
                representation id.

        """
        self._trigger_method(
            "set_selected_representation_id",
            representation_id=representation_id,
        )

    def get_selected_context(self) -> dict[str, str | None]:
        """Obtain selected context.

        Returns:
            dict[str, str | None]: Selected context.

        """
        return self._trigger_getter("get_selected_context")

    def set_expected_selection(
        self,
        folder_id: str,
        task_name: str,
        workfile_name: str | None = None,
        representation_id: str | None = None
    ) -> None:
        """Define what should be selected in UI.

        Expected selection provide a way to define/change selection of
        sequential UI elements. For example, if folder and task should be
        selected a task element should wait until folder element has selected
        folder.

        Triggers 'expected_selection.changed' event.

        Args:
            folder_id (str): Folder id.
            task_name (str): Task name.
            workfile_name (Optional[str]): Workfile name. Used for workarea
                files UI element.
            representation_id (Optional[str]): Representation id. Used for
                published filed UI element.

        """
        self._trigger_method(
            "set_expected_selection",
            folder_id=folder_id,
            task_name=task_name,
            workfile_name=workfile_name,
            representation_id=representation_id,
        )

    def get_expected_selection_data(self) -> dict[str, Any]:
        """Data of expected selection.

        TODOs:
            Return defined object instead of dict.

        Returns:
            dict[str, Any]: Expected selection data.

        """
        return self._trigger_getter("get_expected_selection_data")

    def expected_folder_selected(self, folder_id: str) -> bool:
        """Expected folder was selected in UI.

        Args:
            folder_id (str): Folder id which was selected.

        """
        return self._trigger_getter(
            "expected_folder_selected",
            folder_id=folder_id,
        )

    def expected_task_selected(
        self, folder_id: str, task_name: str
    ) -> bool:
        """Expected task was selected in UI.

        Args:
            folder_id (str): Folder id under which task is.
            task_name (str): Task name which was selected.

        """
        return self._trigger_getter(
            "expected_task_selected",
            folder_id=folder_id,
            task_name=task_name,
        )

    def expected_representation_selected(
        self,
        folder_id: str,
        task_name: str,
        representation_id: str,
    ) -> bool:
        """Expected representation was selected in UI.

        Args:
            folder_id (str): Folder id under which representation is.
            task_name (str): Task name under which representation is.
            representation_id (str): Representation id which was selected.

        """
        return self._trigger_getter(
            "expected_representation_selected",
            folder_id=folder_id,
            task_name=task_name,
            representation_id=representation_id,
        )

    def expected_workfile_selected(
        self, folder_id: str, task_name: str, workfile_name: str
    ) -> bool:
        """Expected workfile was selected in UI.

        Args:
            folder_id (str): Folder id under which workfile is.
            task_name (str): Task name under which workfile is.
            workfile_name (str): Workfile filename which was selected.

        """
        return self._trigger_getter(
            "expected_workfile_selected",
            folder_id=folder_id,
            task_name=task_name,
            workfile_name=workfile_name,
        )

    def go_to_current_context(self) -> None:
        """Set expected selection to current context."""

        self._trigger_method("go_to_current_context")

    def get_folder_items(
        self, project_name: str, sender: str | None = None
    ) -> dict[str, FolderItem]:
        """Folder items to visualize project hierarchy.

        This function may trigger events 'folders.refresh.started' and
        'folders.refresh.finished' which will contain 'sender' value in data.
        That may help to avoid re-refresh of folder items in UI elements.

        Args:
            project_name (str): Project name for which are folders requested.
            sender (str): Who requested folder items.

        Returns:
            dict[str, FolderItem]: Minimum possible information needed
                for visualisation of folder hierarchy.

        """
        return self._trigger_getter(
            "get_folder_items",
            project_name=project_name,
            sender=sender,
        )

    def get_task_items(
        self,
        project_name: str,
        folder_id: str,
        sender: str | None = None,
    ) -> list[TaskItem]:
        """Task items.

        This function may trigger events 'tasks.refresh.started' and
        'tasks.refresh.finished' which will contain 'sender' value in data.
        That may help to avoid re-refresh of task items in UI elements.

        Args:
            project_name (str): Project name for which are tasks requested.
            folder_id (str): Folder ID for which are tasks requested.
            sender (str): Who requested task items.

        Returns:
            list[TaskItem]: Minimum possible information needed
                for visualisation of tasks.

        """
        return self._trigger_getter(
            "get_task_items",
            project_name=project_name,
            folder_id=folder_id,
            sender=sender,
        )

    def get_my_tasks_entity_ids(
        self, project_name: str
    ) -> dict[str, set[str]]:
        return self._trigger_getter(
            "get_my_tasks_entity_ids",
            project_name=project_name,
        )

    def has_unsaved_changes(self) -> bool:
        """Has host unsaved change in currently running session.

        Returns:
            bool: Has unsaved changes.

        """
        return self._trigger_getter("has_unsaved_changes")

    def get_workarea_dir_by_context(
        self, folder_id: str, task_id: str
    ) -> str:
        """Get workarea directory by context.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.

        Returns:
            str: Workarea directory.

        """
        return self._trigger_getter(
            "get_workarea_dir_by_context",
            folder_id=folder_id,
            task_id=task_id,
        )

    def get_workarea_file_items(
        self,
        folder_id: str,
        task_name: str,
        sender: str | None = None,
    ) -> list[WorkfileInfo]:
        """Get workarea file items.

        Args:
            folder_id (str): Folder id.
            task_name (str): Task name.
            sender (str | None): Who requested workarea file items.

        Returns:
            list[WorkfileInfo]: List of workarea file items.

        """
        return self._trigger_getter(
            "get_workarea_file_items",
            folder_id=folder_id,
            task_name=task_name,
            sender=sender,
        )

    def get_workarea_save_as_data(
        self, folder_id: str, task_id: str
    ) -> dict[str, Any]:
        """Prepare data for Save As operation.

        Todos:
            Return defined object instead of dict.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.

        Returns:
            dict[str, Any]: Data for Save As operation.

        """
        return self._trigger_getter(
            "get_workarea_save_as_data",
            folder_id=folder_id,
            task_id=task_id,
        )

    def fill_workarea_filepath(
        self,
        folder_id: str,
        task_id: str,
        extension: str,
        use_last_version: bool,
        version: int,
        comment: str,
    ) -> WorkareaFilepathResult:
        """Calculate workfile path for passed context.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.
            extension (str): File extension.
            use_last_version (bool): Use last version.
            version (int): Version used if 'use_last_version' if 'False'.
            comment (str): User's comment (subversion).

        Returns:
            WorkareaFilepathResult: Result of the operation.

        """
        return self._trigger_getter(
            "fill_workarea_filepath",
            folder_id=folder_id,
            task_id=task_id,
            extension=extension,
            use_last_version=use_last_version,
            version=version,
            comment=comment,
        )

    def get_published_file_items(
        self, folder_id: str, task_id: str
    ) -> list[PublishedWorkfileInfo]:
        """Get published file items.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.

        Returns:
            list[PublishedWorkfileInfo]: List of published file items.

        """
        return self._trigger_getter(
            "get_published_file_items",
            folder_id=folder_id,
            task_id=task_id,
        )

    def get_published_workfile_info(
        self,
        folder_id: str | None,
        representation_id: str | None,
    ) -> PublishedWorkfileWrap:
        """Get published workfile info by representation ID.

        Args:
            folder_id (Optional[str]): Folder id.
            representation_id (Optional[str]): Representation id.

        Returns:
            PublishedWorkfileWrap: Published workfile info or None
                if not found.

        """
        return self._trigger_getter(
            "get_published_workfile_info",
            folder_id=folder_id,
            representation_id=representation_id,
        )

    def get_workfile_info(
        self, folder_id: str, task_id: str, rootless_path: str
    ) -> WorkfileInfo | None:
        """Workfile info from database.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.
            rootless_path (str): Workfile path.

        Returns:
            WorkfileInfo | None: Workfile info or None if was passed
                invalid context.

        """
        return self._trigger_getter(
            "get_workfile_info",
            folder_id=folder_id,
            task_id=task_id,
            rootless_path=rootless_path
        )

    def save_workfile_info(
        self,
        task_id: str,
        rootless_path: str,
        version: int | None = None,
        comment: str | None = None,
        description: str | None = None,
    ) -> None:
        """Save workfile info to database.

        At this moment the only information which can be saved about
            workfile is 'description'.

        If value of 'version', 'comment' or 'description' is 'None' it is not
            added/updated to entity.

        Args:
            task_id (str): Task id.
            rootless_path (str): Rootless workfile path.
            version (Optional[int]): Version of workfile.
            comment (Optional[str]): User's comment (subversion).
            description (Optional[str]): Workfile description.

        """
        self._trigger_method(
            "save_workfile_info",
            task_id=task_id,
            rootless_pat=rootless_path,
            version=version,
            comment=comment,
            description=description,
        )

    def reset(self, force: bool = False) -> None:
        """Reset everything, models, ui etc.

        Triggers 'controller.reset.started' event at the beginning and
        'controller.reset.finished' at the end.

        Args:
            force (bool): Reset also data shared with other tools.

        """
        self._trigger_method("reset", force=force)

    def open_workfile(
        self, folder_id: str, task_id: str, filepath: str
    ) -> None:
        """Open a workfile for context.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.
            filepath (str): Workfile path.

        """
        self._trigger_method(
            "open_workfile",
            folder_id=folder_id,
            task_id=task_id,
            filepath=filepath,
        )

    def save_current_workfile(self) -> None:
        """Save state of current workfile."""

        self._trigger_method("save_current_workfile")

    def save_as_workfile(
        self,
        folder_id: str,
        task_id: str,
        rootless_workdir: str,
        workdir: str,
        filename: str,
        version: int,
        comment: str,
        description: str,
    ) -> None:
        """Save current state of workfile to workarea.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.
            rootless_workdir (str): Workarea directory.
            filename (str): Workarea filename.
            template_key (str): Template key used to get the workdir
                and filename.
            version (int): Version of workfile.
            comment (str): User's comment (subversion).
            description (str): Workfile description.

        """
        self._trigger_method(
            "save_as_workfile",
            folder_id=folder_id,
            task_id=task_id,
            rootless_workdir=rootless_workdir,
            workdir=workdir,
            filename=filename,
            version=version,
            comment=comment,
            description=description,
        )

    def copy_workfile_representation(
        self,
        representation_id: str,
        representation_filepath: str,
        folder_id: str,
        task_id: str,
        workdir: str,
        filename: str,
        rootless_workdir: str,
        version: int,
        comment: str,
        description: str,
    ) -> None:
        """Action to copy published workfile representation to workarea.

        Triggers 'copy_representation.started' event on start and
        'copy_representation.finished' event with '{"failed": bool}'.

        Args:
            representation_id (str): Representation id.
            representation_filepath (str): Path to representation file.
            folder_id (str): Folder id.
            task_id (str): Task id.
            workdir (str): Workarea directory.
            filename (str): Workarea filename.
            rootless_workdir (str): Rootless workdir.
            version (int): Workfile version.
            comment (str): User's comment (subversion).
            description (str): Description note.

        """
        self._trigger_method(
            "copy_workfile_representation",
            representation_id=representation_id,
            representation_filepath=representation_filepath,
            folder_id=folder_id,
            task_id=task_id,
            workdir=workdir,
            filename=filename,
            rootless_workdir=rootless_workdir,
            version=version,
            comment=comment,
            description=description,
        )

    def duplicate_workfile(
        self,
        folder_id: str,
        task_id: str,
        src_filepath: str,
        rootless_workdir: str,
        workdir: str,
        filename: str,
        description: str,
        version: int,
        comment: str,
    ) -> None:
        """Duplicate workfile.

        Workfiles is not opened when done.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.
            src_filepath (str): Source workfile path.
            rootless_workdir (str): Rootless workdir.
            workdir (str): Destination workdir.
            filename (str): Destination filename.
            version (int): Workfile version.
            comment (str): User's comment (subversion).
            description (str): Workfile description.
        """
        self._trigger_method(
            "duplicate_workfile",
            folder_id=folder_id,
            task_id=task_id,
            src_filepath=src_filepath,
            rootless_workdir=rootless_workdir,
            workdir=workdir,
            filename=filename,
            version=version,
            comment=comment,
            description=description,
        )
