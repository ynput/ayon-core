"""Data structures shared by load context and load plugins."""
from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from typing import Any

from .utils import LoadError


@dataclass
class RepresentationContext:
    """Representation with all its parent entities.

    Attributes:
        project_entity (dict[str, Any]): Project entity.
        folder_entity (dict[str, Any]): Folder entity.
        product_entity (dict[str, Any]): Product entity.
        version_entity (dict[str, Any]): Version entity.
        representation_entity (dict[str, Any]): Representation entity.

    """
    project_entity: dict[str, Any]
    folder_entity: dict[str, Any]
    product_entity: dict[str, Any]
    version_entity: dict[str, Any]
    representation_entity: dict[str, Any]

    @property
    def project_name(self) -> str:
        return self.project_entity["name"]

    @property
    def representation_id(self) -> str:
        return self.representation_entity["id"]

    @property
    def representation_name(self) -> str:
        return self.representation_entity["name"]

    @property
    def product_name(self) -> str:
        return self.product_entity["name"]

    @property
    def product_base_type(self) -> str | None:
        return (
            self.product_entity.get("productBaseType")
            or self.product_entity.get("productType")
        )

    @property
    def folder_path(self) -> str:
        return self.folder_entity["path"]

    def to_legacy_dict(self) -> dict[str, Any]:
        """Context in the shape used by 'LoaderPlugin'."""
        return {
            "project": self.project_entity,
            "folder": self.folder_entity,
            "product": self.product_entity,
            "version": self.version_entity,
            "representation": self.representation_entity,
        }

    @classmethod
    def from_legacy_dict(
        cls, context: dict[str, Any]
    ) -> RepresentationContext:
        return cls(
            project_entity=context["project"],
            folder_entity=context["folder"],
            product_entity=context["product"],
            version_entity=context["version"],
            representation_entity=context["representation"],
        )


@dataclass
class LoadInstance:
    """One use of a container in the scene, e.g. a clip on a timeline.

    Some hosts use one loaded item many times, e.g. a media pool item in
        Resolve that is on several timelines. The container is the loaded
        item, each use is a load instance. Project, representation and
        load plugin are those of the container.

    Attributes:
        id (str): Unique within its container. Prefer an id that stays the
            same between collections, e.g. the clip's unique id, so a
            selection in UI survives a refresh.
        label (str): Label shown in UI.
        transient_data (dict[str, Any]): Live scene objects of the load
            instance, e.g. the clip. Never copied.

    """
    id: str
    label: str
    transient_data: dict[str, Any] = field(default_factory=dict)


@dataclass(eq=False)
class ContainerItem:
    """Container item of loaded content.

    Attributes:
        load_plugin_identifier (str): Identifier of the plugin that manages
            the container.
        scene_identifier (str): Unique container id. May be technical, e.g.
            the name of a hidden node.
        project_name (str): Project name.
        representation_id (str): Representation id. 'LoadContext' sets it
            after the plugin updated the container.
        label (str): How the user finds the container in the scene, e.g. a
            node path, namespace or clip name. Not the product name, which
            is the same for each load of a product.
        namespace (str): Group label of container for UI purposes.
        version_locked (bool): Version is locked to ignore
            the last version checks.
        parent_scene_identifier (str | None): Parent container id. For visual
            purposes.
        load_instances (list[LoadInstance]): Uses of the container in the
            scene. Most hosts have none, a container that is loaded but not
            used anywhere has none too.
        transient_data (dict[str, Any]): Data for the load plugin, e.g. the
            live scene node. Never copied or stored. Tools that still work
            with 'host.get_containers()' records, e.g. inventory actions,
            use the record in 'host_record'.

    """
    load_plugin_identifier: str
    scene_identifier: str
    project_name: str
    representation_id: str
    label: str
    namespace: str
    version_locked: bool = False
    parent_scene_identifier: str | None = None
    load_instances: list[LoadInstance] = field(default_factory=list)
    transient_data: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return self.scene_identifier


@dataclass
class LoadItem:
    """Representation to load, with option values.

    Attributes:
        context (RepresentationContext): Representation to load.
        options (dict[str, Any]): Option values for the attribute
            definitions from 'LoadPlugin.get_options'.

    """
    context: RepresentationContext
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class UpdateItem:
    """Container to update to another representation.

    Attributes:
        container (ContainerItem): Container to update.
        context (RepresentationContext): Representation to update to.
        load_instance_ids (list[str]): Load instances of the container to
            update. Empty updates the whole container.

    """
    container: ContainerItem
    context: RepresentationContext
    load_instance_ids: list[str] = field(default_factory=list)


@dataclass
class RemoveItem:
    """Container to remove.

    Attributes:
        container (ContainerItem): Container to remove.
        load_instance_ids (list[str]): Load instances of the container to
            remove. Empty removes the whole container.

    """
    container: ContainerItem
    load_instance_ids: list[str] = field(default_factory=list)


@dataclass
class LoadItemResult:
    """Result of one input item of a batch call.

    Results of a batch call are in the same order as its input items.

    Attributes:
        item (Any): The input item. 'LoadItem' for load, 'UpdateItem' for
            a changed representation and 'ContainerItem' for a version
            update and remove. Plugins return the 'UpdateItem' or
            'RemoveItem' they got.
        containers (list[ContainerItem]): Containers created or updated for
            the item.
        error (str | None): Error message when the item failed.
        traceback (str | None): Traceback of an unexpected error.
        legacy_result (Any): Return value of a legacy 'LoaderPlugin.load'.
            Legacy loaders do not report their containers.

    """
    item: Any
    containers: list[ContainerItem] = field(default_factory=list)
    error: str | None = None
    traceback: str | None = None
    legacy_result: Any = None

    @property
    def success(self) -> bool:
        return self.error is None

    @classmethod
    def from_exception(cls, item: Any, exc: Exception) -> LoadItemResult:
        """Failed result from an exception.

        'LoadError' is a known error and is reported without traceback.
        """
        tb = None
        if not isinstance(exc, LoadError):
            tb = "".join(traceback.format_exception(
                type(exc), exc, exc.__traceback__
            ))
        return cls(item, error=str(exc) or type(exc).__name__, traceback=tb)


@dataclass
class LoadResult:
    """Result of a 'LoadContext' call, one item result per input item."""
    items: list[LoadItemResult] = field(default_factory=list)

    @property
    def containers(self) -> list[ContainerItem]:
        return [
            container
            for item in self.items
            for container in item.containers
        ]

    @property
    def errors(self) -> list[LoadItemResult]:
        return [item for item in self.items if not item.success]

    @property
    def success(self) -> bool:
        return not self.errors
