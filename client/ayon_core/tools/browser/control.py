from __future__ import annotations

import typing
import uuid
from typing import Any

import ayon_api

from ayon_core.lib import NestedCacheItem, Logger
from ayon_core.lib.events import QueuedEventSystem
from ayon_core.pipeline import (
    Anatomy,
    get_current_context,
    registered_host,
)
from ayon_core.host import AbstractHost, ILoadHost
from ayon_core.tools.common_models import (
    SettingsModel,
    ProjectsModel,
    HierarchyModel,
    UsersModel,
    WSEventsModel,
    ThumbnailsModel,
)

from .abstract import (
    AbstractBrowserController,
    ActionItem,
    LoadersGrouping,
    ProductGroupsInfo,
)
from .models import ProductsModel, LoaderActionsModel

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models.settings import TaskSortMode

NOT_SET = object()


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return False
    return True


class BrowserController(AbstractBrowserController):
    """

    Args:
        host (AbstractHost | None): Host object. Defaults to None.
    """

    def __init__(self, host: AbstractHost | None = None) -> None:
        self._log = None
        self._host = host

        self._event_system = self._create_event_system()

        self._project_settings = {}

        self._project_anatomy_cache = NestedCacheItem(
            levels=1, lifetime=60)

        self._projects_model = ProjectsModel(self)
        self._hierarchy_model = HierarchyModel(self)
        self._thumbnails_model = ThumbnailsModel()
        self._products_model = ProductsModel()
        self._loader_actions_model = LoaderActionsModel(self)
        self._users_model = UsersModel(self)
        self._settings_model = SettingsModel()
        self._ws_events_model = WSEventsModel(self)

    @property
    def log(self):
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    # ---------------------------------
    # Implementation of abstract methods
    # ---------------------------------
    def get_window_subtitle(self) -> str | None:
        if self._host is None:
            return None
        return self._host.name

    def process_server_events(self) -> None:
        self._ws_events_model.process_events()

    def check_server_available(self) -> bool:
        return self._ws_events_model.check_server_available()

    def get_server_connection_state(self) -> bool | None:
        return self._ws_events_model.get_connection_state()

    # Events system
    def emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> None:
        """Use implemented event system to trigger event."""

        if data is None:
            data = {}
        self._event_system.emit(topic, data, source)

    def register_event_callback(self, topic, callback):
        self._event_system.add_callback(topic, callback)

    def reset(self):
        self._emit_event("controller.reset.started")

        self._project_settings = {}

        self._project_anatomy_cache.reset()

        self._products_model.reset()
        self._hierarchy_model.reset()
        self._thumbnails_model.reset()
        self._loader_actions_model.reset()
        self._projects_model.reset()
        self._users_model.reset()
        self._settings_model.reset()

        self._projects_model.refresh()

        self._emit_event("controller.reset.finished")

    # Entity model wrappers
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

    def get_folder_items(self, project_name, sender=None):
        return self._hierarchy_model.get_folder_items(project_name, sender)

    def get_task_items(self, project_name, folder_ids, sender=None):
        output = []
        for folder_id in folder_ids:
            output.extend(self._hierarchy_model.get_task_items(
                project_name, folder_id, sender
            ))
        return output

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

    def get_task_type_items(self, project_name, sender=None):
        return self._projects_model.get_task_type_items(
            project_name, sender
        )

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

    def get_task_sorting_mode(self, project_name: str | None) -> TaskSortMode:
        return self._settings_model.get_task_sorting_mode(project_name)

    def get_project_entity(
        self, project_name: str | None
    ) -> dict[str, Any] | None:
        return self._projects_model.get_project_entity(project_name)

    def get_representation_items(
        self, project_name, version_ids
    ):
        return self._products_model.get_repre_items(
            project_name, version_ids
        )

    def get_versions_representation_count(
        self, project_name, version_ids
    ):
        return self._products_model.get_versions_repre_count(
            project_name, version_ids
        )

    def get_product_groups_info(
        self, project_name: str, product_ids: set[str]
    ) -> ProductGroupsInfo:
        return self._products_model.get_product_groups_info(
            project_name, product_ids
        )

    def can_change_products_group(self, project_name: str) -> bool:
        return self._products_model.can_change_products_group(project_name)

    def change_products_group(
        self, project_name: str, product_ids: set[str], group_name: str
    ) -> None:
        self._products_model.change_products_group(
            project_name, product_ids, group_name
        )
        self._emit_event(
            "products.group.changed",
            {
                "project_name": project_name,
                "product_ids": product_ids,
                "group_name": group_name,
            },
        )

    def get_action_items(
        self,
        project_name: str,
        entity_ids: set[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        return self._loader_actions_model.get_action_items(
            project_name, entity_ids, entity_type, loaders_grouping
        )

    def warm_up_action_items(self, project_name: str) -> None:
        self._loader_actions_model.warm_up(project_name)

    def prefetch_version_action_contexts(
        self, project_name: str, version_ids: set[str]
    ) -> None:
        self._loader_actions_model.prefetch_versions_context(
            project_name, version_ids
        )

    def trigger_action_item(
        self,
        identifier: str,
        project_name: str,
        selected_ids: set[str],
        selected_entity_type: str,
        data: dict[str, Any] | None,
        options: dict[str, Any],
        form_values: dict[str, Any],
        alternative_identifier: str | None,
    ):
        self._loader_actions_model.trigger_action_item(
            identifier=identifier,
            project_name=project_name,
            selected_ids=selected_ids,
            selected_entity_type=selected_entity_type,
            data=data,
            options=options,
            form_values=form_values,
            alternative_identifier=alternative_identifier,
        )

    def set_selected_project(self, project_name):
        # ProjectsCombobox does require this method
        pass

    def get_current_context(self):
        if self._host is None:
            return {
                "project_name": None,
                "folder_id": None,
                "task_name": None,
            }
        if hasattr(self._host, "get_current_context"):
            context = self._host.get_current_context()
        else:
            context = get_current_context()
        folder_id = None
        project_name = context.get("project_name")
        folder_path = context.get("folder_path")
        if project_name and folder_path:
            folder_entity = ayon_api.get_folder_by_path(
                project_name, folder_path, fields=["id"]
            )
            if folder_entity:
                folder_id = folder_entity["id"]
        return {
            "project_name": project_name,
            "folder_id": folder_id,
            "task_name": context.get("task_name"),
        }

    def is_loaded_products_supported(self) -> bool:
        return self._get_scene_host() is not None

    def get_loaded_representation_ids(self, project_name: str) -> set[str]:
        host = self._get_scene_host()
        if host is None or not project_name:
            return set()

        if isinstance(host, ILoadHost):
            containers = host.get_containers()
        else:
            containers = host.ls()

        repre_ids = set()
        for container in containers:
            repre_id = container.get("representation")
            if not repre_id or not _is_uuid(repre_id):
                continue

            # Skip representations of other projects
            repre_project = container.get("project_name")
            if repre_project and repre_project != project_name:
                continue
            repre_ids.add(repre_id)
        return repre_ids

    def is_standard_projects_filter_enabled(self):
        return self._host is not None

    def _get_scene_host(self) -> AbstractHost | None:
        # Registered host is used if none was passed, so a host
        #   registered after the controller was created is found too.
        if self._host is not None:
            return self._host
        return registered_host()

    def _create_event_system(self):
        return QueuedEventSystem()

    def _emit_event(self, topic, data=None):
        self._event_system.emit(topic, data or {}, "controller")

    def _get_project_anatomy(self, project_name):
        if not project_name:
            return None
        cache = self._project_anatomy_cache[project_name]
        if not cache.is_valid:
            cache.update_data(Anatomy(project_name))
        return cache.get_data()
