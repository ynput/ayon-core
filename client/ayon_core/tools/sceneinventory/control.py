from typing import Optional

import ayon_api

from ayon_core.lib.events import QueuedEventSystem
from ayon_core.host import ILoadHost
from ayon_core.pipeline import (
    registered_host,
    get_current_context,
)
from ayon_core.pipeline.load import LoadContext
from ayon_core.tools.common_models import (
    HierarchyModel,
    ProjectsModel,
    ProductTypeIconMapping,
    WSEventsModel,
)

from .models import SiteSyncModel, ContainersModel


class SceneInventoryController:
    """This is a temporary controller for AYON.

    Goal of this controller is to provide a way to get current context.

    Also provides (hopefully) cleaner api for site sync.
    """

    def __init__(self, host=None):
        if host is None:
            host = registered_host()
        self._host = host
        self._current_context = None
        self._current_project = None
        self._current_folder_id = None
        self._current_folder_set = False

        self._containers_model = ContainersModel(self)
        self._sitesync_model = SiteSyncModel(self)
        # Switch dialog requirements
        self._hierarchy_model = HierarchyModel(self)
        self._projects_model = ProjectsModel(self)
        self._ws_events_model = WSEventsModel(self)
        self._event_system = self._create_event_system()

    def get_window_subtitle(self) -> Optional[str]:
        if self._host is None:
            return None
        return self._host.name

    def get_host(self) -> ILoadHost:
        return self._host

    def process_server_events(self) -> None:
        self._ws_events_model.process_events()

    def check_server_available(self) -> bool:
        return self._ws_events_model.check_server_available()

    def get_server_connection_state(self) -> Optional[bool]:
        return self._ws_events_model.get_connection_state()

    def emit_event(self, topic, data=None, source=None):
        if data is None:
            data = {}
        self._event_system.emit(topic, data, source)

    def register_event_callback(self, topic, callback):
        self._event_system.add_callback(topic, callback)

    def reset(self, force=False):
        self._current_context = None
        self._current_project = None
        self._current_folder_id = None
        self._current_folder_set = False

        self._containers_model.reset()
        self._sitesync_model.reset()
        self._hierarchy_model.reset(force)

    def get_current_context(self):
        if self._current_context is None:
            if hasattr(self._host, "get_current_context"):
                self._current_context = self._host.get_current_context()
            else:
                self._current_context = get_current_context()
        return self._current_context

    def get_current_project_name(self):
        if self._current_project is None:
            self._current_project = self.get_current_context()["project_name"]
        return self._current_project

    def get_current_folder_id(self):
        if self._current_folder_set:
            return self._current_folder_id

        context = self.get_current_context()
        project_name = context["project_name"]
        folder_path = context.get("folder_path")
        folder_id = None
        if folder_path:
            folder = ayon_api.get_folder_by_path(project_name, folder_path)
            if folder:
                folder_id = folder["id"]

        self._current_folder_id = folder_id
        self._current_folder_set = True
        return self._current_folder_id

    def get_project_status_items(self, project_name=None):
        if project_name is None:
            project_name = self.get_current_project_name()
        return self._projects_model.get_project_status_items(
            project_name, None
        )

    def get_product_type_icons_mapping(
        self, project_name: Optional[str]
    ) -> ProductTypeIconMapping:
        return self._projects_model.get_product_type_icons_mapping(
            project_name
        )

    # Containers methods
    def get_containers(self):
        return self._containers_model.get_containers()

    def get_containers_by_item_ids(self, item_ids):
        return self._containers_model.get_containers_by_item_ids(item_ids)

    def get_container_items(self):
        return self._containers_model.get_container_items()

    def get_container_items_by_id(self, item_ids):
        return self._containers_model.get_container_items_by_id(item_ids)

    def update_containers(self, item_ids, versions):
        """Update containers to versions, one version per item.

        Entities are queried for all containers together and load plugins
            are discovered once.

        Args:
            item_ids (list[str]): Container item ids.
            versions (list[Union[int, HeroVersionType]]): Version per item.

        Returns:
            list[tuple[str, Any, str]]: Item id, version and error message
                of items that failed.

        """
        containers_by_id = self.get_containers_by_item_ids(item_ids)
        load_context = LoadContext(self._host)
        errors = []
        update_item_ids = []
        update_versions = []
        containers = []
        for item_id, version in zip(item_ids, versions):
            record = containers_by_id[item_id]
            if record.get("version_locked"):
                continue
            container = load_context.container_from_host_record(record)
            if container is None:
                errors.append((
                    item_id, version, "Invalid representation id"
                ))
                continue
            update_item_ids.append(item_id)
            update_versions.append(version)
            containers.append(container)

        result = load_context.update_containers(containers, update_versions)
        for item_id, version, item_result in zip(
            update_item_ids, update_versions, result.items
        ):
            if not item_result.success:
                errors.append((item_id, version, item_result.error))
        return errors

    def remove_containers(self, item_ids):
        """Remove containers with their content from the scene.

        Args:
            item_ids (list[str]): Container item ids.

        Returns:
            list[tuple[str, str]]: Item id and error message of items that
                failed.

        """
        containers_by_id = self.get_containers_by_item_ids(item_ids)
        load_context = LoadContext(self._host)
        errors = []
        remove_item_ids = []
        containers = []
        for item_id in item_ids:
            container = load_context.container_from_host_record(
                containers_by_id[item_id]
            )
            if container is None:
                errors.append((item_id, "Invalid representation id"))
                continue
            remove_item_ids.append(item_id)
            containers.append(container)

        result = load_context.remove_containers(containers)
        for item_id, item_result in zip(remove_item_ids, result.items):
            if not item_result.success:
                errors.append((item_id, item_result.error))
        return errors

    def get_representation_info_items(self, project_name, representation_ids):
        return self._containers_model.get_representation_info_items(
            project_name, representation_ids
        )

    def get_version_items(self, project_name, product_ids):
        return self._containers_model.get_version_items(
            project_name, product_ids)

    # Site Sync methods
    def is_sitesync_enabled(self):
        return self._sitesync_model.is_sitesync_enabled()

    def get_sites_information(self, project_name):
        return self._sitesync_model.get_sites_information(project_name)

    def get_site_provider_icons(self):
        return self._sitesync_model.get_site_provider_icons()

    def get_representations_site_progress(
        self, project_name, representation_ids
    ):
        return self._sitesync_model.get_representations_site_progress(
            project_name, representation_ids
        )

    def resync_representations(
        self, project_name, representation_ids, site_type
    ):
        return self._sitesync_model.resync_representations(
            project_name,
            representation_ids,
            site_type
        )

    # Switch dialog methods
    def get_folder_items(self, project_name, sender=None):
        return self._hierarchy_model.get_folder_items(project_name, sender)

    def get_folder_type_items(self, project_name, sender=None):
        return self._projects_model.get_folder_type_items(
            project_name, sender
        )

    def get_folder_label(self, project_name, folder_id):
        if not folder_id:
            return None
        folder_item = self._hierarchy_model.get_folder_item(
            project_name, folder_id)
        if folder_item is None:
            return None
        return folder_item.label

    def _create_event_system(self):
        return QueuedEventSystem()
