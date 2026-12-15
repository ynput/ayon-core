"""Data structures shared by load context and load plugins."""
from __future__ import annotations

import copy
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from ayon_core.lib import Logger, TrackDictChangesItem

from .utils import LoadError

_log = Logger.get_logger(__name__)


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


class ContainerItem:
    """Container item of loaded content.

    Args:
        scene_identifier (str): Unique container id.
        project_name (str): Project name.
        representation_id (str): Representation id.
        label (str): Label of container for UI purposes.
        namespace (str): Group label of container for UI purposes.
        version_locked (bool): Version is locked to ignore
            the last version checks.
        parent_scene_identifier (str | None): Parent container id. For visual
            purposes.
        scene_data (dict[str, Any] | None): Additional data stored to the
            scene, e.g. the host record. 'scene_data' returns a copy, change
            values with 'container[key] = value'.
        transient_data (dict[str, Any] | None): Internal load plugin data
            related to the container. Could be any object e.g. node.

    """
    def __init__(
        self,
        load_plugin_identifier: str,
        scene_identifier: str,
        project_name: str,
        representation_id: str,
        label: str,
        namespace: str,
        *,
        version_locked: bool = False,
        is_dirty: bool = False,
        parent_scene_identifier: str | None = None,
        scene_data: dict[str, Any] | None = None,
        transient_data: dict[str, Any] | None = None,
    ) -> None:
        self._load_plugin_identifier = load_plugin_identifier
        self._scene_identifier = scene_identifier
        self._project_name = project_name
        self._representation_id = representation_id
        self._label = label
        self._namespace = namespace
        self._version_locked = version_locked
        self._is_dirty = is_dirty
        self._parent_scene_identifier = parent_scene_identifier

        if transient_data is None:
            transient_data = {}

        if scene_data is None:
            scene_data = {}

        self._orig_generic_data = {
            "scene_identifier": self._scene_identifier,
            "project_name": self._project_name,
            "representation_id": self._representation_id,
            "label": self._label,
            "namespace": self._namespace,
            "load_plugin_identifier": self._load_plugin_identifier,
            "version_locked": self._version_locked,
            "is_dirty": self._is_dirty,
            "parent_scene_identifier": self._parent_scene_identifier,
        }
        self._scene_data = scene_data
        self._origin_scene_data = dict(scene_data)
        self._transient_data = transient_data

    # --- Dictionary like methods ---
    def __getitem__(self, key: str) -> Any:
        return self._scene_data[key]

    def __contains__(self, key: str) -> bool:
        return key in self._scene_data

    def __setitem__(self, key: str, value: Any) -> None:
        if key in self._scene_data and self._scene_data[key] == value:
            return

        self._scene_data[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self._scene_data.get(key, default)

    def pop(self, key: str, *args, **kwargs) -> Any:
        return self._scene_data.pop(key, *args, **kwargs)

    def keys(self) -> Iterable[str]:
        return self._scene_data.keys()

    def values(self) -> Iterable[Any]:
        return self._scene_data.values()

    def items(self) -> Iterable[tuple[str, Any]]:
        return self._scene_data.items()
    # ------

    def get_scene_identifier(self) -> str:
        return self._scene_identifier

    def get_project_name(self) -> str:
        return self._project_name

    def get_representation_id(self) -> str:
        return self._representation_id

    def set_representation(self, project_name: str, repre_id: str) -> None:
        """Point the container to another representation.

        Called by 'LoadContext' after the plugin updated the container.
            The host record in 'scene_data' is updated too, legacy loaders
            receive it.
        """
        self._project_name = project_name
        self._representation_id = repre_id
        if "representation" in self._scene_data:
            self._scene_data["representation"] = repre_id
        if "project_name" in self._scene_data:
            self._scene_data["project_name"] = project_name

    def get_label(self) -> str:
        return self._label

    def get_namespace(self) -> str:
        return self._namespace

    def get_parent_scene_identifier(self) -> str | None:
        return self._parent_scene_identifier

    def get_is_dirty(self) -> bool:
        return self._is_dirty

    def set_is_dirty(self, dirty: bool) -> None:
        if dirty is self._is_dirty:
            return
        self._is_dirty = dirty
        # TODO trigger event

    def get_version_locked(self) -> bool:
        return self._version_locked

    def set_version_locked(self, version_locked: bool) -> None:
        if self._version_locked == version_locked:
            return
        self._version_locked = version_locked
        # TODO trigger event

    def get_load_plugin_identifier(self) -> str:
        return self._load_plugin_identifier

    def get_scene_data(self) -> dict[str, Any]:
        """Copy of the host record, values are not copied.

        Records may hold scene objects that can't be copied, e.g. a node.
        """
        return dict(self._scene_data)

    def get_origin_scene_data(self) -> dict[str, Any]:
        return dict(self._origin_scene_data)

    def get_transient_data(self) -> dict[str, Any]:
        """Transient data are manager by load plugin.

        Should be used for any arbitrary data needed for a container
            management.

        """
        return self._transient_data

    def get_changes(self) -> TrackDictChangesItem:
        """Calculate and return changes.

        Returns:
            TrackDictChangesItem: Calculated changes on container.

        """
        new_data = {
            "scene_identifier": self._scene_identifier,
            "project_name": self._project_name,
            "representation_id": self._representation_id,
            "label": self._label,
            "namespace": self._namespace,
            "load_plugin_identifier": self._load_plugin_identifier,
            "version_locked": self._version_locked,
            "is_dirty": self._is_dirty,
            "parent_scene_identifier": self._parent_scene_identifier,
            "scene_data": self.get_scene_data(),
        }
        orig_data = copy.deepcopy(self._orig_generic_data)
        orig_data["scene_data"] = self.get_origin_scene_data()
        return TrackDictChangesItem(orig_data, new_data)

    id: str = property(get_scene_identifier)
    scene_identifier: str = property(get_scene_identifier)
    project_name: str = property(get_project_name)
    load_plugin_identifier: str = property(get_load_plugin_identifier)
    representation_id: str = property(get_representation_id)
    label: str = property(get_label)
    namespace: str = property(get_namespace)
    parent_scene_identifier: str | None = property(
        get_parent_scene_identifier
    )
    version_locked: bool = property(get_version_locked, set_version_locked)
    scene_data: dict[str, Any] = property(get_scene_data)
    origin_scene_data: dict[str, Any] = property(get_origin_scene_data)
    transient_data: dict[str, Any] = property(get_transient_data)
    changes: TrackDictChangesItem = property(get_changes)


@dataclass
class LoadItem:
    """Representation to load, with option values.

    Attributes:
        context (RepresentationContext): Representation to load.
        options (dict[str, Any]): Option values for the attribute
            definitions from 'LoadPlugin.get_options'.
        parent_id (str | None): Scene identifier of a parent container,
            e.g. a layout that loads its children.
        namespace (str | None): Namespace the caller asks for, e.g. a layout
            that names its elements. The plugin picks one when not set.
        replaces (ContainerItem | None): Container of another plugin that
            the load replaces in a switch. It is still in the scene during
            the load, e.g. to place the new content where it was and to
            take over its connections. It is removed after the load.

    """
    context: RepresentationContext
    options: dict[str, Any] = field(default_factory=dict)
    parent_id: str | None = None
    namespace: str | None = None
    replaces: ContainerItem | None = None


@dataclass
class LoadItemResult:
    """Result of one input item of a batch call.

    Results of a batch call are in the same order as its input items.

    Attributes:
        item (Any): The input item. 'LoadItem' for load, 'ContainerItem'
            for remove and '(ContainerItem, RepresentationContext)' for
            update and switch.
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


def container_from_host_record(
    record: dict[str, Any],
    load_plugin_identifier: str,
    default_project_name: str,
) -> ContainerItem | None:
    """Convert a container record from 'host.get_containers()'.

    The container is identified by the record's 'scene_identifier', or by
        its 'objectName' when it has none.

    Args:
        record (dict[str, Any]): Container data listed by the host.
        load_plugin_identifier (str): Identifier of the plugin that loaded
            the container.
        default_project_name (str): Project used when the record has none.

    Returns:
        ContainerItem | None: Container, or None when the record has no
            valid representation id.

    """
    object_name = record.get("objectName")
    repre_id = record.get("representation")
    try:
        uuid.UUID(repre_id)
    except (ValueError, TypeError, AttributeError):
        _log.warning(
            f"Container '{object_name}' is skipped, its representation id"
            f" '{repre_id}' is not valid."
        )
        return None

    scene_identifier = record.get("scene_identifier") or object_name
    if not scene_identifier:
        scene_identifier = uuid.uuid4().hex
        _log.warning(
            f"Container of '{load_plugin_identifier}' has no 'objectName',"
            " it gets a new identifier on each listing."
        )

    return ContainerItem(
        load_plugin_identifier=load_plugin_identifier,
        scene_identifier=scene_identifier,
        project_name=record.get("project_name") or default_project_name,
        representation_id=repre_id,
        label=record.get("name"),
        namespace=record.get("namespace"),
        version_locked=bool(record.get("version_locked")),
        scene_data=record,
    )
