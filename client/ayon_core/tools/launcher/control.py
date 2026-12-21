from __future__ import annotations

import json
import typing
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Iterable, Any

from ayon_core.lib import Logger, LocalPreferences
from ayon_core.lib.events import QueuedEventSystem
from ayon_core.addon import AddonsManager, get_addons_manager
from ayon_core.tools.common_models import (
    SettingsModel,
    ProjectsModel,
    HierarchyModel,
    HierarchyExpectedSelection,
    UsersModel,
    WSEventsModel,
    ThumbnailsModel,
    UserItem,
    PreferencesModel,
    PublishedVersionItem,
    PublishedVersionsModel,
    ProductTypeIconMapping,
)

from .abstract import (
    AbstractLauncherFrontEnd,
    AbstractLauncherBackend,
    RecentActionItem,
    WorkfileItem,
)
from .models import (
    LauncherExpectedSelection,
    LauncherSelectionModel,
    ActionsModel,
    ApplicationsModel,
    WorkfilesModel,
)

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models.settings import TaskSortMode

NOT_SET = object()


class BaseLauncherController(
    AbstractLauncherFrontEnd, AbstractLauncherBackend
):
    def __init__(self):
        self._event_system = None
        self._log = None

        # Name of the registry the launcher used before, so its file
        #   'tools/launcher.json' is imported on first use.
        self._launcher_preferences = LocalPreferences("launcher")
        self._preferences_model = PreferencesModel("io.ynput.core.launcher")
        # Context is stored on every change, so a crash doesn't lose it.
        #   A single worker writes them in order, the UI does not wait.
        #   Nothing is selected on start, which doesn't replace the stored.
        self._last_context = {
            "project_name": None,
            "folder_id": None,
            "task_name": None,
        }
        self._last_context_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="LauncherLastContext"
        )
        # Project is selected by the controller, folder and task by the UI
        self._expected_selection = HierarchyExpectedSelection(
            self, handle_project=False
        )

        self._addons_manager = None

        self._settings_model = SettingsModel()
        self._selection_model = LauncherSelectionModel(self)
        self._projects_model = ProjectsModel(self)
        self._hierarchy_model = HierarchyModel(self)
        self._thumbnails_model = ThumbnailsModel()
        self._applications_model = ApplicationsModel(self)
        self._actions_model = ActionsModel(self)
        self._expected_selection = LauncherExpectedSelection(self)
        self._workfiles_model = WorkfilesModel(self)
        self._users_model = UsersModel(self)
        self._published_versions_model = PublishedVersionsModel(self)
        self._ws_events_model = WSEventsModel(self)

    @property
    def log(self):
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    @property
    def event_system(self):
        """Inner event system for launcher tool controller.

        Is used for communication with UI. Event system is created on demand.

        Returns:
            QueuedEventSystem: Event system which can trigger callbacks
                for topics.
        """

        if self._event_system is None:
            self._event_system = QueuedEventSystem()
        return self._event_system

    # ---------------------------------
    # Implementation of abstract methods
    # ---------------------------------
    # Events system
    def emit_event(self, topic, data=None, source=None):
        """Use implemented event system to trigger event."""

        if data is None:
            data = {}
        self.event_system.emit(topic, data, source)

    def register_event_callback(self, topic, callback):
        self.event_system.add_callback(topic, callback)

    def process_server_events(self) -> None:
        self._ws_events_model.process_events()

    def check_server_available(self) -> bool:
        return self._ws_events_model.check_server_available()

    def get_server_connection_state(self) -> bool | None:
        return self._ws_events_model.get_connection_state()

    def get_addons_manager(self) -> AddonsManager:
        if self._addons_manager is None:
            self._addons_manager = get_addons_manager()
        return self._addons_manager

    def get_app_executables_validity(
        self, project_name: str, app_names: Iterable[str]
    ) -> dict[str, bool | None]:
        return self._applications_model.get_executables_validity(
            project_name, app_names
        )

    def get_app_host_icons(
        self, project_name: str | None
    ) -> dict[str, str]:
        return self._applications_model.get_host_icons(project_name)

    def get_grouped_host_names(self) -> list[str | None]:
        try:
            value = self._launcher_preferences.get_item(
                "grouped_hosts", default="[]"
            )
            return json.loads(value)
        except Exception:
            # NOTE This is future-guarding in case we'd change the stored data
            self.log.warning("Failed to get grouped hosts", exc_info=True)
            return []

    def set_grouped_host_names(self, host_names: list[str | None]):
        # JSON string, as in the imported registry of previous versions
        value = json.dumps(host_names)
        self._launcher_preferences.set_item("grouped_hosts", value)

    def get_user_preference(self, key: str) -> Any:
        return self._preferences_model.get_item(key)

    def set_user_preference(self, key: str, value: Any) -> None:
        self._preferences_model.set_item(key, value)

    def get_window_state(self) -> dict[str, Any]:
        return self._launcher_preferences.get_item("window_state", default={})

    def set_window_state(self, state: dict[str, Any]) -> None:
        self._launcher_preferences.set_item("window_state", state)

    def restore_last_context(self) -> bool:
        context = self._launcher_preferences.get_item(
            "last_context", default=None
        )
        if not isinstance(context, dict):
            return False
        project_name = context.get("project_name")
        project_items = self._projects_model.get_project_items(None) or []
        if not any(
            item.name == project_name and item.active
            for item in project_items
        ):
            return False

        self.set_selected_project(project_name)
        self._expected_selection.set_expected_selection(
            project_name, context.get("folder_id"), context.get("task_name")
        )
        return True

    def get_expected_selection_data(self) -> dict[str, Any]:
        return self._expected_selection.get_expected_selection_data()

    def expected_folder_selected(self, folder_id: Optional[str]) -> None:
        self._expected_selection.expected_folder_selected(folder_id)

    def expected_task_selected(
        self, folder_id: Optional[str], task_name: Optional[str]
    ) -> None:
        self._expected_selection.expected_task_selected(folder_id, task_name)

    # Entity items for UI
    def get_project_items(self, sender=None):
        return self._projects_model.get_project_items(sender)

    def get_folder_type_items(self, project_name, sender=None):
        return self._projects_model.get_folder_type_items(
            project_name, sender
        )

    def get_project_status_items(self, project_name, sender=None):
        return self._projects_model.get_project_status_items(
            project_name, sender
        )

    def get_task_type_items(self, project_name, sender=None):
        return self._projects_model.get_task_type_items(
            project_name, sender
        )

    def get_folder_items(self, project_name, sender=None):
        return self._hierarchy_model.get_folder_items(project_name, sender)

    def get_task_items(self, project_name, folder_id, sender=None):
        return self._hierarchy_model.get_task_items(
            project_name, folder_id, sender
        )

    def get_thumbnail_paths(
        self,
        project_name,
        entity_type,
        entity_ids,
        use_server_fallback=True,
    ):
        return self._thumbnails_model.get_thumbnail_paths(
            project_name, entity_type, entity_ids, use_server_fallback
        )

    # Project settings for applications actions
    def get_project_settings(self, project_name):
        return self._settings_model.get_settings(project_name)

    def get_task_sorting_mode(self, project_name: str | None) -> TaskSortMode:
        return self._settings_model.get_task_sorting_mode(project_name)

    # Entity for backend
    def get_project_entity(self, project_name):
        return self._projects_model.get_project_entity(project_name)

    def get_product_type_icons_mapping(
        self, project_name: Optional[str]
    ) -> ProductTypeIconMapping:
        return self._projects_model.get_product_type_icons_mapping(
            project_name
        )

    def get_folder_entity(self, project_name, folder_id):
        return self._hierarchy_model.get_folder_entity(
            project_name, folder_id)

    def get_task_entity(self, project_name, task_id):
        return self._hierarchy_model.get_task_entity(project_name, task_id)

    # Selection methods
    def get_selected_project_name(self):
        return self._selection_model.get_selected_project_name()

    def set_selected_project(self, project_name):
        self._selection_model.set_selected_project(project_name)
        self._store_last_context()

    def get_selected_folder_id(self):
        return self._selection_model.get_selected_folder_id()

    def set_selected_folder(self, folder_id):
        self._selection_model.set_selected_folder(folder_id)
        self._store_last_context()

    def get_selected_task_id(self):
        return self._selection_model.get_selected_task_id()

    def get_selected_task_name(self):
        return self._selection_model.get_selected_task_name()

    def set_selected_task(self, task_id, task_name):
        self._selection_model.set_selected_task(task_id, task_name)
        self._store_last_context()

    def set_selected_workfile(self, workfile_id):
        self._selection_model.set_selected_workfile(workfile_id)

    def get_selected_context(self):
        return {
            "project_name": self.get_selected_project_name(),
            "folder_id": self.get_selected_folder_id(),
            "task_id": self.get_selected_task_id(),
            "task_name": self.get_selected_task_name(),
        }

    # Workfiles
    def get_workfile_items(
        self,
        project_name: Optional[str],
        task_id: Optional[str],
    ) -> list[WorkfileItem]:
        return self._workfiles_model.get_workfile_items(
            project_name,
            task_id,
        )

    def get_published_version_items(
        self,
        project_name: str,
        folder_id: str,
        rootless_paths: list[str],
    ) -> dict[str, list[PublishedVersionItem]]:
        return self._published_versions_model.get_version_items(
            project_name, folder_id, rootless_paths
        )

    def get_user_items_by_name(
        self, project_name: Optional[str]
    ) -> dict[str, UserItem]:
        return self._users_model.get_user_items_by_name(project_name)

    # Actions
    def get_action_items(
        self, project_name, folder_id, task_id, workfile_id
    ):
        return self._actions_model.get_action_items(
            project_name, folder_id, task_id, workfile_id
        )

    def trigger_action(
        self,
        identifier,
        project_name,
        folder_id,
        task_id,
        workfile_id,
    ):
        self._actions_model.trigger_action(
            identifier,
            project_name,
            folder_id,
            task_id,
            workfile_id,
        )

    def trigger_webaction(self, context, action_label, form_data=None):
        self._actions_model.trigger_webaction(
            context, action_label, form_data
        )

    def get_action_config_values(self, context):
        return self._actions_model.get_action_config_values(context)

    def set_action_config_values(self, context, values):
        return self._actions_model.set_action_config_values(context, values)

    # General methods
    def refresh(self, force=False):
        self._emit_event("controller.refresh.started")

        self._settings_model.reset()
        self._projects_model.reset()
        self._hierarchy_model.reset(force)
        self._thumbnails_model.reset()
        self._users_model.reset()
        self._workfiles_model.reset()
        self._applications_model.reset()
        if force:
            self._published_versions_model.reset()

        self._actions_model.refresh()
        self._projects_model.refresh()

        self._emit_event("controller.refresh.finished")

    def refresh_actions(self):
        self._emit_event("controller.refresh.actions.started")

        # Refresh project settings (used for actions discovery)
        self._settings_model.reset()
        # Refresh projects - they define applications
        self._projects_model.reset()
        # Refresh actions
        self._actions_model.refresh()
        # Reset workfiles model
        self._workfiles_model.reset()

        self._emit_event("controller.refresh.actions.finished")

    def get_my_tasks_entity_ids(
        self, project_name: str
    ) -> dict[str, list[str]]:
        username = self._users_model.get_current_username()
        assignees = []
        if username:
            assignees.append(username)
        return self._hierarchy_model.get_entity_ids_for_assignees(
            project_name, assignees
        )

    def _store_last_context(self) -> None:
        context = {
            "project_name": self.get_selected_project_name(),
            "folder_id": self.get_selected_folder_id(),
            "task_name": self.get_selected_task_name(),
        }
        if context == self._last_context:
            return
        self._last_context = context
        self._last_context_executor.submit(
            self._launcher_preferences.set_item, "last_context", context
        )

    def _emit_event(self, topic, data=None):
        self.emit_event(topic, data, "controller")

    # Recent actions
    def get_recent_action_items(self) -> list[RecentActionItem]:
        return self._actions_model.get_recent_action_items()

    def are_recent_action_items_loaded(self) -> bool:
        return self._actions_model.are_recent_action_items_loaded()

    def is_recent_actions_supported(self) -> Optional[bool]:
        return self._actions_model.is_recent_actions_supported()

    def refresh_recent_action_items(self):
        self._actions_model.refresh_recent_action_items()

    def set_recent_action_favorite(self, record_id: str, favorite: bool):
        self._actions_model.set_recent_action_favorite(record_id, favorite)

    def remove_recent_action(self, record_id: str):
        self._actions_model.remove_recent_action(record_id)

    def refresh_recent_action_icons(self, record_ids):
        self._actions_model.refresh_recent_action_icons(record_ids)

    def trigger_recent_action(self, record_id: str):
        self._actions_model.trigger_recent_action(record_id)

    def apply_recent_action_context(self, record_id: str):
        """Ask the UI to navigate to the context of a recent action.

        This is the "Locate" affordance - it does not re-run the action.

        Only states which context is expected to end up selected, the
        widgets select it once their data is loaded and report the
        selection back like for any selection made by the user. A project
        or folder that does not exist anymore is reported instead, as is
        an inactive project, which the launcher does not list.
        """
        item = self._actions_model.get_recent_action_item(record_id)
        if item is None:
            return

        project_name = item.project_name
        project_entity = None
        if project_name:
            project_entity = self.get_project_entity(project_name)
        if project_entity and not project_entity["active"]:
            self.emit_event(
                "recent_action.project_inactive",
                {"record_id": record_id, "project_name": project_name},
            )
            return

        missing = None
        if project_name and not project_entity:
            missing = ("project", project_name)
        elif (
            item.folder_id
            and not self.get_folder_entity(project_name, item.folder_id)
        ):
            missing = ("folder", item.folder_path)
        if missing:
            entity_type, label = missing
            self.emit_event(
                "recent_action.context_not_found",
                {
                    "record_id": record_id,
                    "entity_type": entity_type,
                    "label": label,
                },
            )
            return

        # Tasks are selected by name, which may have changed since the
        #   entry was stored.
        task_name = item.task_name
        if project_name and item.task_id:
            task_entity = self.get_task_entity(project_name, item.task_id)
            if task_entity:
                task_name = task_entity["name"]

        self._expected_selection.set_expected_selection(
            item.project_name,
            item.folder_id,
            task_name,
            item.workfile_id,
        )

    # Expected selection
    def get_expected_selection_data(self):
        return self._expected_selection.get_expected_selection_data()

    def expected_project_selected(self, project_name):
        self._expected_selection.expected_project_selected(project_name)

    def expected_folder_selected(self, folder_id):
        self._expected_selection.expected_folder_selected(folder_id)

    def expected_task_selected(self, folder_id, task_name):
        self._expected_selection.expected_task_selected(
            folder_id, task_name
        )

    def expected_workfile_selected(self, workfile_id):
        self._expected_selection.expected_workfile_selected(workfile_id)
