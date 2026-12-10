from __future__ import annotations

from typing import Any, Optional

import ayon_api

from ayon_core.lib import Logger
from ayon_core.lib.events import QueuedEventSystem
from ayon_core.host import ILoadHost
from ayon_core.pipeline import (
    registered_host,
    get_current_context,
    discover_inventory_actions,
    update_container,
    remove_container,
)
from ayon_core.pipeline.load import (
    discover_loader_plugins,
    switch_container,
    get_repres_contexts,
    loaders_from_repre_context,
    LoaderSwitchNotImplementedError,
    IncompatibleLoaderError,
    LoaderNotFoundError,
)
from ayon_core.tools.common_models import (
    HierarchyModel,
    ProjectsModel,
    ProductTypeIconMapping,
    WSEventsModel,
)

from .abstract import (
    AbstractSceneInventoryController,
    InventoryActionItem,
    InventoryActionResult,
    SwitchLoaderItem,
)
from .models import SiteSyncModel, ContainersModel

DEFAULT_ACTION_COLOR = "#fb9c15"


def _get_plugin_icon(
    plugin: Any, default_color: str
) -> Optional[dict[str, Any]]:
    """Icon definition of inventory action or loader plugin.

    Plugins define font-awesome icon name as string or icon definition.
    """
    icon = getattr(plugin, "icon", None)
    if not icon:
        return None
    if isinstance(icon, dict):
        return icon
    color = getattr(plugin, "color", None) or default_color
    return {
        "type": "awesome-font",
        "name": icon,
        "color": color,
    }


def _get_plugin_identifier(plugin: type) -> str:
    return plugin.__name__


class SceneInventoryController(AbstractSceneInventoryController):
    """Controller of Scene Inventory tool running in the host process.

    All methods using the host or pipeline logic are implemented here,
    so the UI can run in a separate process.
    """

    def __init__(self, host=None):
        if host is None:
            host = registered_host()
        self._host = host
        self._current_context = None
        self._current_project = None
        self._current_folder_id = None
        self._current_folder_set = False
        self._log = Logger.get_logger(self.__class__.__name__)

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

    def get_project_items(self, sender=None):
        return self._projects_model.get_project_items(sender)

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
        """Containers of the host.

        Not available in UI, containers can contain host objects.
        """
        return self._containers_model.get_containers()

    def get_containers_by_item_ids(self, item_ids):
        """Containers of the host by item ids.

        Not available in UI, containers can contain host objects.
        """
        return self._containers_model.get_containers_by_item_ids(item_ids)

    def get_container_items(self):
        return self._containers_model.get_container_items()

    def get_container_items_by_id(self, item_ids):
        return self._containers_model.get_container_items_by_id(item_ids)

    def get_representation_info_items(self, project_name, representation_ids):
        return self._containers_model.get_representation_info_items(
            project_name, representation_ids
        )

    def get_version_items(self, project_name, product_ids):
        return self._containers_model.get_version_items(
            project_name, product_ids)

    def update_containers(self, item_ids, versions):
        # We allow a unique version to be specified per item. In that case
        # the length must match with the items
        if len(item_ids) != len(versions):
            raise ValueError(
                "Number of items mismatches number of versions: "
                f"{len(item_ids)} items - {len(versions)} versions"
            )

        containers_by_id = self.get_containers_by_item_ids(item_ids)
        errors = {}
        for item_id, version in zip(item_ids, versions):
            container = containers_by_id.get(item_id)
            if container is None:
                errors[item_id] = "Container was not found."
                continue
            if container.get("version_locked"):
                continue
            try:
                update_container(container, version)
            except Exception as exc:
                self._log.warning("Update failed", exc_info=True)
                errors[item_id] = str(exc)
        return errors

    def remove_containers(self, item_ids):
        containers_by_id = self.get_containers_by_item_ids(item_ids)
        errors = {}
        for item_id in item_ids:
            container = containers_by_id.get(item_id)
            if container is None:
                continue
            try:
                remove_container(container)
            except Exception as exc:
                self._log.warning("Remove failed", exc_info=True)
                errors[item_id] = str(exc)
        return errors

    # Inventory actions
    def get_inventory_action_items(self, item_ids):
        containers = self._get_action_containers(item_ids)
        output = []
        for plugin in discover_inventory_actions():
            try:
                if not any(plugin.is_compatible(c) for c in containers):
                    continue
            except Exception:
                self._log.warning(
                    f"Failed to check compatibility of '{plugin}'",
                    exc_info=True,
                )
                continue
            output.append(InventoryActionItem(
                identifier=_get_plugin_identifier(plugin),
                label=plugin.label or plugin.__name__,
                icon=_get_plugin_icon(plugin, DEFAULT_ACTION_COLOR),
                order=plugin.order,
            ))
        output.sort(key=lambda item: item.order)
        return output

    def trigger_inventory_action(self, identifier, item_ids):
        plugin = next(
            (
                plugin
                for plugin in discover_inventory_actions()
                if _get_plugin_identifier(plugin) == identifier
            ),
            None
        )
        if plugin is None:
            raise ValueError(f"Inventory action '{identifier}' not found.")

        containers_by_id = self.get_containers_by_item_ids(item_ids)
        containers = [
            container
            for container in containers_by_id.values()
            if container is not None
        ]
        result = plugin().process(containers)
        return InventoryActionResult.from_action_result(result)

    # Switch dialog methods
    def get_switch_loader_items(self, project_name, representation_ids):
        output = []
        for loader in self._get_switch_loaders(
            project_name, representation_ids
        ):
            output.append(SwitchLoaderItem(
                identifier=_get_plugin_identifier(loader),
                label=getattr(loader, "label", None) or loader.__name__,
                icon=_get_plugin_icon(loader, "white"),
                order=loader.order,
            ))
        return output

    def switch_containers(
        self,
        project_name,
        representation_id_by_item_id,
        loader_identifier=None,
    ):
        loader = None
        if loader_identifier:
            loader = next(
                (
                    loader
                    for loader in discover_loader_plugins()
                    if _get_plugin_identifier(loader) == loader_identifier
                ),
                None
            )
            if loader is None:
                raise ValueError(f"Loader '{loader_identifier}' not found.")

        repre_entities_by_id = {
            repre_entity["id"]: repre_entity
            for repre_entity in ayon_api.get_representations(
                project_name,
                representation_ids=set(
                    representation_id_by_item_id.values()
                ),
            )
        }
        containers_by_id = self.get_containers_by_item_ids(
            representation_id_by_item_id.keys()
        )
        errors = {}
        for item_id, repre_id in representation_id_by_item_id.items():
            container = containers_by_id.get(item_id)
            repre_entity = repre_entities_by_id.get(repre_id)
            if container is None:
                errors[item_id] = "Container was not found."
                continue
            if repre_entity is None:
                errors[item_id] = f"Representation '{repre_id}' not found."
                continue
            try:
                switch_container(
                    container,
                    repre_entity,
                    loader,
                    project_name=project_name,
                )
            except (
                LoaderSwitchNotImplementedError,
                IncompatibleLoaderError,
                LoaderNotFoundError,
            ) as exc:
                self._log.warning(
                    "Couldn't switch asset: %s", exc, exc_info=True
                )
                errors[item_id] = str(exc)
            except Exception:
                self._log.warning(
                    "Couldn't switch asset. See traceback for more"
                    " information.",
                    exc_info=True,
                )
                errors[item_id] = (
                    "Switch asset failed. "
                    "Search console log for more details."
                )
        return errors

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

    def get_folder_entities(self, project_name, folder_ids, fields=None):
        return list(ayon_api.get_folders(
            project_name,
            folder_ids=folder_ids,
            active=None,
            fields=fields,
        ))

    def get_product_entities(
        self,
        project_name,
        product_ids=None,
        folder_ids=None,
        product_names=None,
        fields=None,
        active=True,
    ):
        return list(ayon_api.get_products(
            project_name,
            product_ids=product_ids,
            folder_ids=folder_ids,
            product_names=product_names,
            fields=fields,
            active=active,
        ))

    def get_version_entities(
        self,
        project_name,
        version_ids=None,
        product_ids=None,
        fields=None,
    ):
        return list(ayon_api.get_versions(
            project_name,
            version_ids=version_ids,
            product_ids=product_ids,
            fields=fields,
        ))

    def get_last_version_entities(
        self, project_name, product_ids, fields=None
    ):
        return ayon_api.get_last_versions(
            project_name, product_ids, fields=fields
        )

    def get_representation_entities(
        self,
        project_name,
        representation_ids=None,
        version_ids=None,
        representation_names=None,
        names_by_version_ids=None,
        fields=None,
    ):
        return list(ayon_api.get_representations(
            project_name,
            representation_ids=representation_ids,
            version_ids=version_ids,
            representation_names=representation_names,
            names_by_version_ids=names_by_version_ids,
            fields=fields,
        ))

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

    def _get_action_containers(self, item_ids):
        # Feed an empty dict if no selection, this will ensure the compat
        #   lookup always work, so plugin can interact with Scene Inventory
        #   reversely.
        if not item_ids:
            return [{}]
        containers_by_id = self.get_containers_by_item_ids(item_ids)
        return [
            container
            for container in containers_by_id.values()
            if container is not None
        ]

    def _get_switch_loaders(self, project_name, representation_ids):
        repre_contexts = None
        if representation_ids:
            repre_contexts = get_repres_contexts(
                representation_ids, project_name
            )

        if not repre_contexts:
            return []

        available_loaders = []
        for loader_plugin in discover_loader_plugins():
            # Skip loaders without switch method
            if not hasattr(loader_plugin, "switch"):
                continue

            # Skip utility loaders
            if getattr(loader_plugin, "is_utility", False):
                continue
            available_loaders.append(loader_plugin)

        loaders = None
        for repre_context in repre_contexts.values():
            _loaders = set(loaders_from_repre_context(
                available_loaders, repre_context
            ))
            if loaders is None:
                loaders = _loaders
            else:
                loaders = _loaders.intersection(loaders)

            if not loaders:
                break

        if not loaders:
            return []
        return list(loaders)

    def _create_event_system(self):
        return QueuedEventSystem()
