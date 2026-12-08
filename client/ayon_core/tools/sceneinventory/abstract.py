"""Interface of Scene Inventory controller used by the UI.

The UI must use only methods of 'AbstractSceneInventoryController', so
it can run in a process without the host (DCC) and without pipeline
logic. All objects returned by the methods can be converted to JSON
data.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import typing
from typing import Any, Callable, Optional

if typing.TYPE_CHECKING:
    from ayon_core.pipeline.load import HeroVersionType
    from ayon_core.tools.common_models import (
        FolderItem,
        FolderTypeItem,
        ProductTypeIconMapping,
        ProjectItem,
        StatusItem,
    )

    VersionValue = int | HeroVersionType


class ContainerItem:
    """Container loaded in the scene.

    Args:
        representation_id (str): Loaded representation id.
        loader_name (str): Name of loader plugin used to load it.
        namespace (str): Namespace of the container.
        object_name (str): Object name of the container.
        item_id (str): Unique id of the item, used to reference
            the container in the host.
        project_name (str): Project of the representation.
        version_locked (bool): Version of the container is locked.

    """
    def __init__(
        self,
        representation_id: str,
        loader_name: str,
        namespace: str,
        object_name: str,
        item_id: str,
        project_name: str,
        version_locked: bool,
    ) -> None:
        self.representation_id = representation_id
        self.loader_name = loader_name
        self.object_name = object_name
        self.namespace = namespace
        self.item_id = item_id
        self.project_name = project_name
        self.version_locked = version_locked

    @classmethod
    def from_container_data(
        cls, current_project_name: str, container: dict[str, Any]
    ) -> ContainerItem:
        import uuid

        return cls(
            representation_id=container["representation"],
            loader_name=container["loader"],
            namespace=container["namespace"],
            object_name=container["objectName"],
            item_id=uuid.uuid4().hex,
            project_name=container.get(
                "project_name", current_project_name
            ),
            version_locked=container.get("version_locked", False),
        )

    def to_data(self) -> dict[str, Any]:
        return {
            "representation_id": self.representation_id,
            "loader_name": self.loader_name,
            "namespace": self.namespace,
            "object_name": self.object_name,
            "item_id": self.item_id,
            "project_name": self.project_name,
            "version_locked": self.version_locked,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> ContainerItem:
        return cls(**data)


class RepresentationInfo:
    """Information about representation hierarchy of a container."""
    def __init__(
        self,
        folder_id: Optional[str],
        folder_path: Optional[str],
        product_id: Optional[str],
        product_name: Optional[str],
        product_type: Optional[str],
        product_type_icon: Any,
        product_group: Optional[str],
        version_id: Optional[str],
        representation_name: Optional[str],
    ) -> None:
        self.folder_id = folder_id
        self.folder_path = folder_path
        self.product_id = product_id
        self.product_name = product_name
        self.product_type = product_type
        self.product_type_icon = product_type_icon
        self.product_group = product_group
        self.version_id = version_id
        self.representation_name = representation_name
        self._is_valid = None

    @property
    def is_valid(self) -> bool:
        if self._is_valid is None:
            self._is_valid = (
                self.folder_id is not None
                and self.product_id is not None
                and self.version_id is not None
                and self.representation_name is not None
            )
        return self._is_valid

    @classmethod
    def new_invalid(cls) -> RepresentationInfo:
        return cls(
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        )

    def to_data(self) -> dict[str, Any]:
        return {
            "folder_id": self.folder_id,
            "folder_path": self.folder_path,
            "product_id": self.product_id,
            "product_name": self.product_name,
            "product_type": self.product_type,
            "product_type_icon": self.product_type_icon,
            "product_group": self.product_group,
            "version_id": self.version_id,
            "representation_name": self.representation_name,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> RepresentationInfo:
        return cls(**data)


class VersionItem:
    """Version of a product."""
    def __init__(
        self,
        version_id: str,
        product_id: str,
        version: int,
        status: str,
        is_latest: bool,
        is_last_approved: bool,
    ) -> None:
        self.version_id: str = version_id
        self.product_id: str = product_id
        self.version: int = version
        self.status: str = status
        self.is_latest: bool = is_latest
        self.is_last_approved: bool = is_last_approved

    @property
    def is_hero(self) -> bool:
        return self.version < 0

    @classmethod
    def from_entity(
        cls,
        version_entity: dict[str, Any],
        is_latest: bool,
        is_last_approved: bool,
    ) -> VersionItem:
        return cls(
            version_id=version_entity["id"],
            product_id=version_entity["productId"],
            version=version_entity["version"],
            status=version_entity["status"],
            is_latest=is_latest,
            is_last_approved=is_last_approved,
        )

    def to_data(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id,
            "product_id": self.product_id,
            "version": self.version,
            "status": self.status,
            "is_latest": self.is_latest,
            "is_last_approved": self.is_last_approved,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> VersionItem:
        return cls(**data)


class InventoryActionItem:
    """Inventory action plugin that can be used on selected containers.

    Args:
        identifier (str): Identifier of the action plugin.
        label (str): Label shown in UI.
        icon (Optional[dict[str, Any]]): Icon definition.
        order (int): Order of the action.

    """
    def __init__(
        self,
        identifier: str,
        label: str,
        icon: Optional[dict[str, Any]],
        order: int,
    ) -> None:
        self.identifier = identifier
        self.label = label
        self.icon = icon
        self.order = order

    def to_data(self) -> dict[str, Any]:
        return {
            "identifier": self.identifier,
            "label": self.label,
            "icon": self.icon,
            "order": self.order,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> InventoryActionItem:
        return cls(**data)


class InventoryActionResult:
    """Result of inventory action.

    Args:
        refresh (bool): Containers changed and UI should refresh.
        object_names (Optional[list[str]]): Object names of containers
            to select.
        options (Optional[dict[str, Any]]): Selection options, 'clear'
            and 'mode' are supported.

    """
    def __init__(
        self,
        refresh: bool,
        object_names: Optional[list[str]] = None,
        options: Optional[dict[str, Any]] = None,
    ) -> None:
        self.refresh = refresh
        self.object_names = object_names
        self.options = options

    @classmethod
    def from_action_result(cls, result: Any) -> InventoryActionResult:
        """Convert value returned by 'InventoryAction.process'."""
        if not result:
            return cls(False)

        if isinstance(result, (list, set, tuple)):
            return cls(True, list(result))

        if isinstance(result, dict):
            return cls(
                True,
                list(result["objectNames"]),
                result.get("options"),
            )
        return cls(True)

    def to_data(self) -> dict[str, Any]:
        return {
            "refresh": self.refresh,
            "object_names": self.object_names,
            "options": self.options,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> InventoryActionResult:
        return cls(**data)


class SwitchLoaderItem:
    """Loader plugin that can be used to switch containers.

    Args:
        identifier (str): Identifier of the loader plugin.
        label (str): Label shown in UI.
        icon (Optional[dict[str, Any]]): Icon definition.
        order (int): Order of the loader.

    """
    def __init__(
        self,
        identifier: str,
        label: str,
        icon: Optional[dict[str, Any]],
        order: int,
    ) -> None:
        self.identifier = identifier
        self.label = label
        self.icon = icon
        self.order = order

    def to_data(self) -> dict[str, Any]:
        return {
            "identifier": self.identifier,
            "label": self.label,
            "icon": self.icon,
            "order": self.order,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> SwitchLoaderItem:
        return cls(**data)


class AbstractSceneInventoryController(ABC):
    """Controller used by Scene Inventory UI."""

    @abstractmethod
    def get_window_subtitle(self) -> Optional[str]:
        """Subtitle of the window, name of the host."""
        pass

    @abstractmethod
    def emit_event(
        self,
        topic: str,
        data: Optional[dict[str, Any]] = None,
        source: Optional[str] = None,
    ) -> None:
        pass

    @abstractmethod
    def register_event_callback(
        self, topic: str, callback: Callable
    ) -> None:
        pass

    @abstractmethod
    def reset(self, force: bool = False) -> None:
        """Reset cached data, containers are collected again."""
        pass

    # Server connection
    @abstractmethod
    def process_server_events(self) -> None:
        pass

    @abstractmethod
    def check_server_available(self) -> bool:
        pass

    @abstractmethod
    def get_server_connection_state(self) -> Optional[bool]:
        pass

    # Context
    @abstractmethod
    def get_current_context(self) -> dict[str, Optional[str]]:
        """Current context of the host."""
        pass

    @abstractmethod
    def get_current_project_name(self) -> Optional[str]:
        pass

    @abstractmethod
    def get_current_folder_id(self) -> Optional[str]:
        pass

    # Projects
    @abstractmethod
    def get_project_items(
        self, sender: Optional[str] = None
    ) -> list[ProjectItem]:
        pass

    @abstractmethod
    def get_project_status_items(
        self, project_name: Optional[str] = None
    ) -> list[StatusItem]:
        pass

    @abstractmethod
    def get_product_type_icons_mapping(
        self, project_name: Optional[str]
    ) -> ProductTypeIconMapping:
        pass

    # Containers
    @abstractmethod
    def get_container_items(self) -> list[ContainerItem]:
        """Items of containers loaded in the scene."""
        pass

    @abstractmethod
    def get_container_items_by_id(
        self, item_ids: set[str]
    ) -> dict[str, Optional[ContainerItem]]:
        pass

    @abstractmethod
    def get_representation_info_items(
        self, project_name: str, representation_ids: set[str]
    ) -> dict[str, RepresentationInfo]:
        pass

    @abstractmethod
    def get_version_items(
        self, project_name: str, product_ids: set[str]
    ) -> dict[str, dict[str, VersionItem]]:
        pass

    @abstractmethod
    def update_containers(
        self,
        item_ids: list[str],
        versions: list[VersionValue],
    ) -> dict[str, str]:
        """Update containers to versions.

        Containers with locked version are skipped.

        Args:
            item_ids (list[str]): Container item ids.
            versions (list[VersionValue]): Version per item, '-1' is
                the latest version, 'HeroVersionType' the hero version.

        Returns:
            dict[str, str]: Error message by item id of failed updates.

        """
        pass

    @abstractmethod
    def remove_containers(self, item_ids: list[str]) -> dict[str, str]:
        """Remove containers from the scene.

        Args:
            item_ids (list[str]): Container item ids.

        Returns:
            dict[str, str]: Error message by item id of failed removals.

        """
        pass

    # Inventory actions
    @abstractmethod
    def get_inventory_action_items(
        self, item_ids: set[str]
    ) -> list[InventoryActionItem]:
        """Inventory actions compatible with any of the containers.

        Args:
            item_ids (set[str]): Selected container item ids, all actions
                compatible with an empty container are returned if empty.

        Returns:
            list[InventoryActionItem]: Action items sorted by order.

        """
        pass

    @abstractmethod
    def trigger_inventory_action(
        self, identifier: str, item_ids: set[str]
    ) -> InventoryActionResult:
        """Run inventory action on containers.

        Args:
            identifier (str): Action identifier.
            item_ids (set[str]): Container item ids.

        Returns:
            InventoryActionResult: Result of the action.

        """
        pass

    # Switch dialog
    @abstractmethod
    def get_switch_loader_items(
        self, project_name: str, representation_ids: set[str]
    ) -> list[SwitchLoaderItem]:
        """Loaders that can switch containers to all representations."""
        pass

    @abstractmethod
    def switch_containers(
        self,
        project_name: str,
        representation_id_by_item_id: dict[str, str],
        loader_identifier: Optional[str] = None,
    ) -> dict[str, str]:
        """Switch containers to other representations.

        Args:
            project_name (str): Project of the representations.
            representation_id_by_item_id (dict[str, str]): Representation
                id to switch to by container item id.
            loader_identifier (Optional[str]): Loader used to switch,
                loader of the container is used if not passed.

        Returns:
            dict[str, str]: Error message by item id of failed switches.

        """
        pass

    @abstractmethod
    def get_folder_items(
        self, project_name: str, sender: Optional[str] = None
    ) -> dict[str, FolderItem]:
        pass

    @abstractmethod
    def get_folder_type_items(
        self, project_name: str, sender: Optional[str] = None
    ) -> list[FolderTypeItem]:
        pass

    @abstractmethod
    def get_folder_label(
        self, project_name: str, folder_id: Optional[str]
    ) -> Optional[str]:
        pass

    @abstractmethod
    def get_folder_entities(
        self,
        project_name: str,
        folder_ids: set[str],
        fields: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        """Folder entities including inactive folders."""
        pass

    @abstractmethod
    def get_product_entities(
        self,
        project_name: str,
        product_ids: Optional[set[str]] = None,
        folder_ids: Optional[set[str]] = None,
        product_names: Optional[set[str]] = None,
        fields: Optional[set[str]] = None,
        active: Optional[bool] = True,
    ) -> list[dict[str, Any]]:
        """Product entities, 'active' set to 'None' to get all."""
        pass

    @abstractmethod
    def get_version_entities(
        self,
        project_name: str,
        version_ids: Optional[set[str]] = None,
        product_ids: Optional[set[str]] = None,
        fields: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        pass

    @abstractmethod
    def get_last_version_entities(
        self,
        project_name: str,
        product_ids: set[str],
        fields: Optional[set[str]] = None,
    ) -> dict[str, dict[str, Any]]:
        """Last versions by product id."""
        pass

    @abstractmethod
    def get_representation_entities(
        self,
        project_name: str,
        representation_ids: Optional[set[str]] = None,
        version_ids: Optional[set[str]] = None,
        representation_names: Optional[set[str]] = None,
        names_by_version_ids: Optional[dict[str, list[str]]] = None,
        fields: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        pass

    # Site Sync
    @abstractmethod
    def is_sitesync_enabled(self) -> bool:
        pass

    @abstractmethod
    def get_sites_information(
        self, project_name: str
    ) -> dict[str, Any]:
        pass

    @abstractmethod
    def get_site_provider_icons(self) -> dict[str, str]:
        pass

    @abstractmethod
    def get_representations_site_progress(
        self, project_name: str, representation_ids: set[str]
    ) -> dict[str, dict[str, float]]:
        pass

    @abstractmethod
    def resync_representations(
        self,
        project_name: str,
        representation_ids: set[str],
        site_type: str,
    ) -> None:
        pass
