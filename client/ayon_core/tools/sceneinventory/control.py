from typing import Optional

import ayon_api

from ayon_core.lib.events import QueuedEventSystem
from ayon_core.host import ILoadHost
from ayon_core.pipeline import (
    registered_host,
    get_current_context,
)
from ayon_core.pipeline.load import (
    HeroVersionType,
    LoadContext,
    UpdateItem,
)
from ayon_core.tools.common_models import (
    HierarchyModel,
    ProjectsModel,
    ProductTypeIconMapping,
    WSEventsModel,
)

from .models import SiteSyncModel, ContainersModel

CONTAINER_CHANGED_ERROR = "Changed in the scene since the last refresh"


def _get_version_key(version):
    return isinstance(version, HeroVersionType), int(version)


class SceneInventoryController:
    """This is a temporary controller for AYON.

    Goal of this controller is to provide a way to get current context.

    Also provides (hopefully) cleaner api for site sync.
    """

    def __init__(self, host=None):
        if host is None:
            host = registered_host()
        self._host = host
        self._load_context = None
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
        self._load_context = None
        self._current_context = None
        self._current_project = None
        self._current_folder_id = None
        self._current_folder_set = False

        self._containers_model.reset(force)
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

    def get_project_anatomy_tags(self, project_name):
        return self._projects_model.get_project_anatomy_tags(project_name)

    def get_user_full_names(self, usernames):
        return self._containers_model.get_user_full_names(usernames)

    def get_attribute_definitions(self) -> dict[str, dict[str, dict]]:
        """Product and version attribute definitions by entity type."""
        return {
            entity_type: ayon_api.get_attributes_for_type(entity_type)
            for entity_type in ("product", "version")
        }

    # Containers methods
    def get_containers(self):
        """Host records of the containers, e.g. for inventory actions."""
        return self._containers_model.get_containers()

    def get_containers_by_item_ids(self, item_ids):
        """Host records by item id, items without a record are skipped."""
        return self._containers_model.get_containers_by_item_ids(item_ids)

    def get_container_items(self):
        return self._containers_model.get_container_items()

    def have_containers_changed(self) -> bool:
        """Whether the scene has other containers than the listed ones."""
        return self._containers_model.have_containers_changed()

    def get_container_items_by_id(self, item_ids):
        return self._containers_model.get_container_items_by_id(item_ids)

    def update_containers(self, item_ids, versions):
        """Update containers to versions, one version per item.

        Entities are queried for all containers together and load plugins
            are discovered once. Version locked containers are skipped,
            load instance items update their load instances.

        Args:
            item_ids (list[str]): Container or load instance item ids.
            versions (list[Union[int, HeroVersionType]]): Version per item.

        Returns:
            list[tuple[str, Any, str]]: Item id, version and error message
                of items that failed.

        """
        items_by_id = self.get_container_items_by_id(item_ids)
        update_item_ids = []
        update_versions = []
        for item_id, version in zip(item_ids, versions):
            item = items_by_id.get(item_id)
            if item is not None and item.version_locked:
                continue
            update_item_ids.append(item_id)
            update_versions.append(version)

        errors = []
        containers = []
        container_versions = []
        load_instance_ids = []
        update_indexes = []
        for container, ids, indexes in self._get_load_items(
            update_item_ids,
            [_get_version_key(version) for version in update_versions],
        ):
            if container is None:
                errors.extend(
                    (
                        update_item_ids[index],
                        update_versions[index],
                        CONTAINER_CHANGED_ERROR,
                    )
                    for index in indexes
                )
                continue
            containers.append(container)
            container_versions.append(update_versions[indexes[0]])
            load_instance_ids.append(ids)
            update_indexes.append(indexes)

        result = self.get_load_context().update_containers(
            containers, container_versions, load_instance_ids
        )
        for indexes, item_result in zip(update_indexes, result.items):
            if not item_result.success:
                errors.extend(
                    (
                        update_item_ids[index],
                        update_versions[index],
                        item_result.error,
                    )
                    for index in indexes
                )
        return errors

    def remove_containers(self, item_ids):
        """Remove containers or load instances from the scene.

        Args:
            item_ids (list[str]): Container or load instance item ids.

        Returns:
            list[tuple[str, str]]: Item id and error message of items that
                failed.

        """
        errors = []
        containers = []
        load_instance_ids = []
        remove_indexes = []
        for container, ids, indexes in self._get_load_items(
            item_ids, [None] * len(item_ids)
        ):
            if container is None:
                errors.extend(
                    (item_ids[index], CONTAINER_CHANGED_ERROR)
                    for index in indexes
                )
                continue
            containers.append(container)
            load_instance_ids.append(ids)
            remove_indexes.append(indexes)

        result = self.get_load_context().remove_containers(
            containers, load_instance_ids
        )
        for indexes, item_result in zip(remove_indexes, result.items):
            if not item_result.success:
                errors.extend(
                    (item_ids[index], item_result.error) for index in indexes
                )
        return errors

    def change_representations(
        self, project_name, item_ids, representation_ids
    ):
        """Update containers to other representations.

        Used to switch containers to another folder, product or
            representation. Each container is updated by the plugin that
            loaded it, which must be able to load the representation.

        Args:
            project_name (str): Project of the representations.
            item_ids (list[str]): Container or load instance item ids.
            representation_ids (list[str]): Representation id per item.

        Returns:
            list[tuple[str, str]]: Item id and error message of items that
                failed.

        """
        load_context = self.get_load_context()
        contexts = load_context.get_representation_contexts(
            representation_ids, project_name
        )
        errors = []
        update_indexes = []
        items = []
        for container, ids, indexes in self._get_load_items(
            item_ids, representation_ids
        ):
            repre_id = representation_ids[indexes[0]]
            context = contexts.get(repre_id)
            error = None
            if container is None:
                error = CONTAINER_CHANGED_ERROR
            elif context is None:
                error = f"Representation '{repre_id}' not found"
            if error:
                errors.extend((item_ids[index], error) for index in indexes)
                continue
            update_indexes.append(indexes)
            items.append(UpdateItem(container, context, ids))

        result = load_context.change_representations(items)
        for indexes, item_result in zip(update_indexes, result.items):
            if not item_result.success:
                errors.extend(
                    (item_ids[index], item_result.error) for index in indexes
                )
        return errors

    def get_load_context(self) -> LoadContext:
        if self._load_context is None:
            self._load_context = LoadContext(self._host)
        return self._load_context

    def _get_load_items(self, item_ids, keys):
        """Containers and load instance ids to change, per container and key.

        Load instance items of one container with the same key are merged
            into one change of their load instances. A container item with
            the same key changes the whole container.

        Args:
            item_ids (list[str]): Container or load instance item ids.
            keys (list[Hashable]): Target per item, e.g. a version.

        Returns:
            list[tuple[Optional[ContainerItem], list[str], list[int]]]:
                Load container, load instance ids and indexes of the items,
                in order of the items. The container is None when it changed
                in the scene.

        """
        containers_by_item_id = self._containers_model.get_load_containers(
            item_ids
        )
        items_by_id = self.get_container_items_by_id(item_ids)
        output = []
        merged = {}
        for index, (item_id, key) in enumerate(zip(item_ids, keys)):
            container = containers_by_item_id[item_id]
            if container is None:
                output.append((None, [], [index]))
                continue
            _, indexes, load_instance_ids = merged.setdefault(
                (container.id, key), (container, [], [])
            )
            indexes.append(index)
            load_instance_ids.append(items_by_id[item_id].load_instance_id)

        for container, indexes, load_instance_ids in merged.values():
            if None in load_instance_ids:
                load_instance_ids = []
            output.append((container, load_instance_ids, indexes))
        return output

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
