from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import typing
from typing import Optional, Any, Iterable

from ayon_core.addon import AddonsManager
from ayon_core.tools.common_models import (
    ProjectItem,
    FolderItem,
    FolderTypeItem,
    TaskItem,
    TaskTypeItem,
    UserItem,
    PublishedVersionItem,
    ProductTypeIconMapping,
)

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models.settings import TaskSortMode


@dataclass
class WebactionContext:
    """Context used for methods related to webactions."""
    identifier: str
    project_name: str
    folder_id: str
    task_id: str
    workfile_id: str
    addon_name: str
    addon_version: str


@dataclass
class ActionItem:
    """Item representing single action to trigger.

    Attributes:
        action_type (Literal["webaction", "local"]): Type of action.
        identifier (str): Unique identifier of action item.
        order (int): Action ordering.
        suborder (int): Internal ordering used for webactions order.
        label (str): Action label.
        variant_label (Optional[str]): Variant label, full label is
            concatenated with space. Actions are grouped under single
            action if it has same 'label' and have set 'variant_label'.
        full_label (str): Full label, if not set it is generated
            from 'label' and 'variant_label'.
        icon (dict[str, str]): Icon definition.
        addon_name (Optional[str]): Addon name.
        addon_version (Optional[str]): Addon version.
        config_fields (list[dict]): Config fields for webaction.
        description (Optional[str]): Short description of the action.

    """
    action_type: str
    identifier: str
    order: int
    suborder: int
    label: str
    variant_label: Optional[str]
    full_label: str
    icon: Optional[dict[str, str]]
    config_fields: list[dict]
    addon_name: Optional[str] = None
    addon_version: Optional[str] = None
    description: Optional[str] = None


@dataclass
class WorkfileItem:
    workfile_id: str
    filename: str
    rootless_path: str
    exists: bool
    host_name: str | None
    icon: str | None
    version: int | None
    updated_at_time: float | None
    file_size: int | None = None
    updated_by: str | None = None
    description: str = ""


class AbstractLauncherCommon(ABC):
    @abstractmethod
    def register_event_callback(self, topic, callback):
        """Register event callback.

        Listen for events with given topic.

        Args:
            topic (str): Name of topic.
            callback (Callable): Callback that will be called when event
                is triggered.
        """

        pass


class AbstractLauncherBackend(AbstractLauncherCommon):
    @abstractmethod
    def emit_event(self, topic, data=None, source=None):
        """Emit event.

        Args:
            topic (str): Event topic used for callbacks filtering.
            data (Optional[dict[str, Any]]): Event data.
            source (Optional[str]): Event source.
        """

        pass

    @abstractmethod
    def get_addons_manager(self) -> AddonsManager:
        pass

    @abstractmethod
    def get_app_executables_validity(
        self, project_name: str, app_names: Iterable[str]
    ) -> dict[str, bool | None]:
        """Get validity of application executables on this machine.

        Args:
            project_name (str): Project name.
            app_names (Iterable[str]): Full names of applications.

        Returns:
            dict[str, bool | None]: Validity by full application name.
                'None' means unknown validity. Applications without known
                validity may be missing.

        """
        pass

    @abstractmethod
    def get_app_host_icons(
        self, project_name: str | None
    ) -> dict[str, str]:
        """Get icon urls of application hosts.

        Args:
            project_name (str | None): Project name.

        Returns:
            dict[str, str]: Icon url by host name.

        """
        pass

    @abstractmethod
    def get_project_settings(self, project_name):
        """Project settings for current project.

        Args:
            project_name (str | None): Project name.

        Returns:
            dict[str, Any]: Project settings.
        """

        pass

    @abstractmethod
    def get_project_entity(self, project_name):
        """Get project entity by name.

        Args:
            project_name (str): Project name.

        Returns:
            dict[str, Any]: Project entity data.
        """

        pass

    @abstractmethod
    def get_product_type_icons_mapping(
        self, project_name: Optional[str]
    ) -> ProductTypeIconMapping:
        """Product type icons mapping.

        Args:
            project_name (Optional[str]): Project name.

        Returns:
            ProductTypeIconMapping: Product type icons mapping.

        """
        pass

    @abstractmethod
    def get_folder_entity(self, project_name, folder_id):
        """Get folder entity by id.

        Args:
            project_name (str): Project name.
            folder_id (str): Folder id.

        Returns:
            dict[str, Any]: Folder entity data.
        """

        pass

    @abstractmethod
    def get_task_entity(self, project_name, task_id):
        """Get task entity by id.

        Args:
            project_name (str): Project name.
            task_id (str): Task id.

        Returns:
            dict[str, Any]: Task entity data.
        """

        pass


class AbstractLauncherFrontEnd(AbstractLauncherCommon):
    @abstractmethod
    def process_server_events(self) -> None:
        """Process AYON server events received via websocket.

        Server events are received in a background thread and are queued.
        This method must be called from the main (UI) thread periodically,
        the queued events are emitted as controller events:
        - "ayon.connection.opened"
        - "ayon.connection.closed"
        - "ayon.auth.failed"
        - "ayon.server.restart"

        """
        pass

    @abstractmethod
    def check_server_available(self) -> bool:
        """Check if server is available.

        Request to server is sent only if the connection state is not
        known yet. Starts listening to server events, so
        "ayon.connection.opened" is emitted once connection is established.

        Can be used to postpone refresh of UI until the server is available.

        Returns:
            bool: 'False' if server is not available.

        """
        pass

    @abstractmethod
    def get_server_connection_state(self) -> bool | None:
        """Server connection state.

        Returns:
            bool | None: 'True' if connected, 'False' if disconnected
                and 'None' if state is not known yet.

        """
        pass

    @abstractmethod
    def get_task_sorting_mode(self, project_name: str | None) -> TaskSortMode:
        """Used by tasks widget to define how tasks are sorted.

        Args:
            project_name (str | None): Name of the project.

        Returns:
            TaskSortMode: Task sorting mode.

        """

    @abstractmethod
    def get_grouped_host_names(self) -> list[str | None]:
        """Get list of host names that will group workfiles."""

    @abstractmethod
    def set_grouped_host_names(self, host_names: list[str | None]):
        """Set list of host names that will group workfiles."""

    @abstractmethod
    def get_user_preference(self, key: str) -> Any:
        """Preference of the user for the tool, e.g. how a list looks.

        Stored on the server, so it follows the user to other machines.
        Received on first call, which blocks.

        Args:
            key (str): Key of the preference, e.g. 'folders'.

        Returns:
            Any: Stored value, 'None' if the user did not store it.

        """
        pass

    @abstractmethod
    def set_user_preference(self, key: str, value: Any) -> None:
        """Store preference of the user, without waiting for the server.

        Args:
            key (str): Key of the preference, e.g. 'folders'.
            value (Any): JSON serializable value.

        """
        pass

    @abstractmethod
    def get_window_state(self) -> dict[str, Any]:
        """Geometry of the window and its splitters, on this machine."""
        pass

    @abstractmethod
    def set_window_state(self, state: dict[str, Any]) -> None:
        """Store geometry of the window and its splitters on this machine.

        Args:
            state (dict[str, Any]): State of the window.

        """
        pass

    @abstractmethod
    def restore_last_context(self) -> bool:
        """Select the context the user was at when Launcher ran last time.

        The last selected project, folder and task are stored on this
        machine on every change. The project is selected right away,
        folder and task once they are loaded, see
        'get_expected_selection_data'. Projects should be loaded.

        Returns:
            bool: Whether the context is being selected, 'False' if none
                is stored or its project is not available.

        """
        pass

    @abstractmethod
    def get_expected_selection_data(self) -> dict[str, Any]:
        """Folder and task the UI should select, once loaded.

        Changes are triggered with 'expected_selection_changed' event.

        Returns:
            dict[str, Any]: Expected selection data, see
                'HierarchyExpectedSelection'.

        """
        pass

    @abstractmethod
    def expected_folder_selected(self, folder_id: Optional[str]) -> None:
        """UI selected the expected folder.

        Args:
            folder_id (Optional[str]): Id of the selected folder.

        """
        pass

    @abstractmethod
    def expected_task_selected(
        self, folder_id: Optional[str], task_name: Optional[str]
    ) -> None:
        """UI selected the expected task.

        Args:
            folder_id (Optional[str]): Id of folder of the task.
            task_name (Optional[str]): Name of the selected task.

        """
        pass

    # Entity items for UI
    @abstractmethod
    def get_project_items(
        self, sender: Optional[str] = None
    ) -> list[ProjectItem]:
        """Project items for all projects.

        This function may trigger events 'projects.refresh.started' and
        'projects.refresh.finished' which will contain 'sender' value in data.
        That may help to avoid re-refresh of project items in UI elements.

        Args:
            sender (str): Who requested folder items.

        Returns:
            list[ProjectItem]: Minimum possible information needed
                for visualisation of folder hierarchy.

        """
        pass

    @abstractmethod
    def get_folder_type_items(
        self, project_name: str, sender: Optional[str] = None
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
        pass

    @abstractmethod
    def get_task_type_items(
        self, project_name: str, sender: Optional[str] = None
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
        pass

    @abstractmethod
    def get_folder_items(
        self, project_name: str, sender: Optional[str] = None
    ) -> list[FolderItem]:
        """Folder items to visualize project hierarchy.

        This function may trigger events 'folders.refresh.started' and
        'folders.refresh.finished' which will contain 'sender' value in data.
        That may help to avoid re-refresh of folder items in UI elements.

        Args:
            project_name (str): Project name.
            sender (str): Who requested folder items.

        Returns:
            list[FolderItem]: Minimum possible information needed
                for visualisation of folder hierarchy.

        """
        pass

    @abstractmethod
    def get_task_items(
        self, project_name: str, folder_id: str, sender: Optional[str] = None
    ) -> list[TaskItem]:
        """Task items.

        This function may trigger events 'tasks.refresh.started' and
        'tasks.refresh.finished' which will contain 'sender' value in data.
        That may help to avoid re-refresh of task items in UI elements.

        Args:
            project_name (str): Project name.
            folder_id (str): Folder ID for which are tasks requested.
            sender (str): Who requested folder items.

        Returns:
            list[TaskItem]: Minimum possible information needed
                for visualisation of tasks.

        """
        pass

    @abstractmethod
    def get_thumbnail_paths(
        self,
        project_name: str,
        entity_type: str,
        entity_ids: set[str],
        use_server_fallback: bool = True,
    ) -> dict[str, Optional[str]]:
        """Get paths to thumbnails of entities.

        Thumbnails that are not cached yet are downloaded from server, so
        the method should not be called from the main thread.

        Args:
            project_name (str): Project name.
            entity_type (str): Entity type, e.g. 'folder' or 'task'.
            entity_ids (set[str]): Entity ids.
            use_server_fallback (bool): Let the server resolve thumbnails
                of entities without own thumbnail, like AYON frontend
                does. Requires a request for each such entity.

        Returns:
            dict[str, Optional[str]]: Thumbnail path by entity id.

        """
        pass

    @abstractmethod
    def get_selected_project_name(self) -> Optional[str]:
        """Selected project name.

        Returns:
            Optional[str]: Selected project name.

        """
        pass

    @abstractmethod
    def get_selected_folder_id(self) -> Optional[str]:
        """Selected folder id.

        Returns:
            Optional[str]: Selected folder id.

        """
        pass

    @abstractmethod
    def get_selected_task_id(self) -> Optional[str]:
        """Selected task id.

        Returns:
            Optional[str]: Selected task id.

        """
        pass

    @abstractmethod
    def get_selected_task_name(self) -> Optional[str]:
        """Selected task name.

        Returns:
            Optional[str]: Selected task name.

        """
        pass

    @abstractmethod
    def get_selected_context(self) -> dict[str, Optional[str]]:
        """Get whole selected context.

        Example:
            {
                "project_name": self.get_selected_project_name(),
                "folder_id": self.get_selected_folder_id(),
                "task_id": self.get_selected_task_id(),
                "task_name": self.get_selected_task_name(),
            }

        Returns:
            dict[str, Optional[str]]: Selected context.

        """
        pass

    @abstractmethod
    def set_selected_project(self, project_name: Optional[str]):
        """Change selected folder.

        Args:
            project_name (Optional[str]): Project nameor None if no project
                is selected.

        """
        pass

    @abstractmethod
    def set_selected_folder(self, folder_id: Optional[str]):
        """Change selected folder.

        Args:
            folder_id (Optional[str]): Folder id or None if no folder
                is selected.

        """
        pass

    @abstractmethod
    def set_selected_task(
        self, task_id: Optional[str], task_name: Optional[str]
    ):
        """Change selected task.

        Args:
            task_id (Optional[str]): Task id or None if no task
                is selected.
            task_name (Optional[str]): Task name or None if no task
                is selected.

        """
        pass

    @abstractmethod
    def set_selected_workfile(self, workfile_id: Optional[str]):
        """Change selected workfile.

        Args:
            workfile_id (Optional[str]): Workfile id or None.

        """
        pass

    # Actions
    @abstractmethod
    def get_action_items(
        self,
        project_name: Optional[str],
        folder_id: Optional[str],
        task_id: Optional[str],
        workfile_id: Optional[str],
    ) -> list[ActionItem]:
        """Get action items for given context.

        Args:
            project_name (Optional[str]): Project name.
            folder_id (Optional[str]): Folder id.
            task_id (Optional[str]): Task id.
            workfile_id (Optional[str]): Workfile id.

        Returns:
            list[ActionItem]: List of action items that should be shown
                for given context.

        """
        pass

    @abstractmethod
    def trigger_action(
        self,
        action_id: str,
        project_name: Optional[str],
        folder_id: Optional[str],
        task_id: Optional[str],
        workfile_id: Optional[str],
    ):
        """Trigger action on given context.

        Args:
            action_id (str): Action identifier.
            project_name (Optional[str]): Project name.
            folder_id (Optional[str]): Folder id.
            task_id (Optional[str]): Task id.
            workfile_id (Optional[str]): Task id.

        """
        pass

    @abstractmethod
    def trigger_webaction(
        self,
        context: WebactionContext,
        action_label: str,
        form_data: Optional[dict[str, Any]] = None,
    ):
        """Trigger action on the given context.

        Args:
            context (WebactionContext): Webaction context.
            action_label (str): Action label.
            form_data (Optional[dict[str, Any]]): Form values of action.

        """
        pass

    @abstractmethod
    def get_action_config_values(
        self, context: WebactionContext
    ) -> dict[str, Any]:
        """Get action config values.

        Args:
            context (WebactionContext): Webaction context.

        Returns:
            dict[str, Any]: Action config values.

        """
        pass

    @abstractmethod
    def set_action_config_values(
        self,
        context: WebactionContext,
        values: dict[str, Any],
    ):
        """Set action config values.

        Args:
            context (WebactionContext): Webaction context.
            values (dict[str, Any]): Action config values.

        """
        pass

    @abstractmethod
    def refresh(self, force=False):
        """Refresh everything, models, ui etc.

        Triggers 'controller.refresh.started' event at the beginning and
        'controller.refresh.finished' at the end.

        Args:
            force (bool): Reset also data shared with other tools, e.g.
                folders hierarchy. Should be used when user explicitly
                asks for a refresh.
        """

        pass

    @abstractmethod
    def refresh_actions(self):
        """Refresh actions and all related data.

        Triggers 'controller.refresh.actions.started' event at the beginning
        and 'controller.refresh.actions.finished' at the end.
        """
        pass

    @abstractmethod
    def get_my_tasks_entity_ids(
        self, project_name: str
    ) -> dict[str, list[str]]:
        """Get entity ids for my tasks.

        Args:
            project_name (str): Project name.

        Returns:
            dict[str, list[str]]: Folder and task ids.

        """
        pass

    @abstractmethod
    def get_workfile_items(
        self,
        project_name: Optional[str],
        task_id: Optional[str],
    ) -> list[WorkfileItem]:
        """Get workfile items for a given context.

        Args:
            project_name (Optional[str]): Project name.
            task_id (Optional[str]): Task id.

        Returns:
            list[WorkfileItem]: List of workfile items.

        """
        pass

    @abstractmethod
    def get_published_version_items(
        self,
        project_name: str,
        folder_id: str,
        rootless_paths: list[str],
    ) -> dict[str, list[PublishedVersionItem]]:
        """Versions published from workfiles.

        Versions are cached per folder until the launcher is refreshed
        with 'force'. Versions that are not cached are queried from the
        server, the method should not be called from the main thread.

        Args:
            project_name (str): Project name.
            folder_id (str): Id of folder the workfiles belong to.
            rootless_paths (list[str]): Rootless paths of workfiles.

        Returns:
            dict[str, list[PublishedVersionItem]]: Published versions by
                rootless path of the workfile.

        """
        pass

    @abstractmethod
    def get_user_items_by_name(
        self, project_name: Optional[str]
    ) -> dict[str, UserItem]:
        """Get user items of a project.

        Users are queried from the server if they are not cached, so
        the method should not be called from the main thread.

        Args:
            project_name (Optional[str]): Project name.

        Returns:
            dict[str, UserItem]: User items by username.

        """
        pass
