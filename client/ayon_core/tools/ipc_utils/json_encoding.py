"""JSON encoding of AYON tools objects for IPC communication.

Objects are encoded as dictionaries with '__obj_type__' key that is used
    to find the decoder.

Use 'register_json_type' to add support for custom objects, e.g. for host
    specific UIs.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from ayon_core.ipc_communication import JSONCodec
from ayon_core.host.interfaces import WorkfileInfo
from ayon_core.host import PublishedWorkfileInfo
from ayon_core.lib import get_icon_def_from_data, IconBase
from ayon_core.lib.attribute_definitions import (
    AbstractAttrDef,
    deserialize_attr_def,
)
from ayon_core.pipeline.actions import (
    LoaderActionResult,
    WorkfileActionResult,
)
from ayon_core.pipeline.create import InstanceContextInfo, ConvertorItem
from ayon_core.pipeline.publish import PublishReport
from ayon_core.tools.common_models import (
    TagItem,
    ProductTypeIconMapping,
    ProjectItem,
    StatusItem,
    FolderItem,
    TaskItem,
    FolderTypeItem,
    TaskTypeItem,
    UserItem,
)
from ayon_core.tools.loader.abstract import (
    ProductItem,
    ProductTypeItem,
    RepreItem,
    ActionItem,
    ProductTypesFilter,
)
from ayon_core.tools.publisher.models.create import (
    InstanceItem,
    CreatorItem,
)
from ayon_core.tools.publisher.models.publish import (
    UIPublishErrorReport,
    UIFailInfo,
)
from ayon_core.tools.publisher.abstract import (
    CommentDef,
    PublishAttrDefsInfo,
)
from ayon_core.tools.workfiles.abstract import (
    WorkareaFilepathResult,
    PublishedWorkfileWrap,
    ActionSelectionData,
    ActionItem as WorkfileActionItem,
)

OBJ_TYPE_ID_KEY = "__obj_type__"


@dataclass
class _JSONType:
    type_id: str
    cls: type
    to_data: Callable[[Any], dict[str, Any]]
    from_data: Callable[[dict[str, Any]], Any]


_JSON_TYPES_BY_CLS: dict[type, _JSONType] = {}
_JSON_TYPES_BY_ID: dict[str, _JSONType] = {}


def register_json_type(
    cls: type,
    type_id: str | None = None,
    to_data: Callable[[Any], dict[str, Any]] | None = None,
    from_data: Callable[[dict[str, Any]], Any] | None = None,
) -> None:
    """Register an object type that can be passed via IPC as JSON.

    Both processes must register the type with the same type id.

    Args:
        cls (type): Object type. Subclasses are encoded too.
        type_id (str | None): Unique identifier of the type. Class name
            is used if not passed.
        to_data (Callable[[Any], dict[str, Any]] | None): Convert object
            to JSON serializable dictionary. 'obj.to_data()' is used
            if not passed.
        from_data (Callable[[dict[str, Any]], Any] | None): Create
            object from the dictionary. 'cls.from_data' is used if not
            passed.

    """
    if type_id is None:
        type_id = cls.__name__
    if to_data is None:
        def to_data(obj):
            return obj.to_data()
    if from_data is None:
        from_data = cls.from_data

    existing = _JSON_TYPES_BY_ID.get(type_id)
    if existing is not None:
        if existing.cls is cls:
            return
        raise ValueError(
            f"JSON type id '{type_id}' is already registered"
            f" for '{existing.cls.__name__}'."
        )

    if cls in _JSON_TYPES_BY_CLS:
        raise ValueError(f"Type '{cls.__name__}' is already registered.")

    item = _JSONType(type_id, cls, to_data, from_data)
    _JSON_TYPES_BY_CLS[cls] = item
    _JSON_TYPES_BY_ID[type_id] = item


def _get_json_type(obj: Any) -> _JSONType | None:
    # The most specific registered class of the object is used
    for cls in type(obj).__mro__:
        item = _JSON_TYPES_BY_CLS.get(cls)
        if item is not None:
            return item
    return None


class DataEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, set):
            return {
                OBJ_TYPE_ID_KEY: "py_set",
                "data": list(obj),
            }

        item = _get_json_type(obj)
        if item is not None:
            data = dict(item.to_data(obj))
            data[OBJ_TYPE_ID_KEY] = item.type_id
            return data

        return super().default(obj)


class DataDecoder(json.JSONDecoder):
    def __init__(self, **kwargs):
        kwargs["object_hook"] = self._object_hook
        super().__init__(**kwargs)

    def _object_hook(self, obj):
        type_id = obj.pop(OBJ_TYPE_ID_KEY, None)
        if type_id is None:
            return obj

        if type_id == "py_set":
            return set(obj["data"])

        item = _JSON_TYPES_BY_ID.get(type_id)
        if item is None:
            raise ValueError(f"Unknown JSON object type '{type_id}'.")
        return item.from_data(obj)


def get_tools_json_codec() -> JSONCodec:
    """JSON codec that supports AYON tools objects."""
    return JSONCodec(DataEncoder, DataDecoder)


# Base types
register_json_type(
    IconBase, from_data=get_icon_def_from_data
)
register_json_type(
    AbstractAttrDef,
    to_data=lambda obj: obj.serialize(),
    from_data=deserialize_attr_def,
)
for _cls in (
    # Common
    ProjectItem,
    StatusItem,
    FolderTypeItem,
    TaskTypeItem,
    FolderItem,
    TaskItem,
    UserItem,
    TagItem,
    ProductTypeIconMapping,
    # Loader
    ProductTypeItem,
    ProductItem,
    RepreItem,
    ActionItem,
    ProductTypesFilter,
    # Publisher
    ConvertorItem,
    CommentDef,
    CreatorItem,
    PublishReport,
    UIPublishErrorReport,
    UIFailInfo,
    PublishAttrDefsInfo,
    InstanceContextInfo,
    InstanceItem,
    # Workfiles
    WorkfileInfo,
    WorkareaFilepathResult,
    PublishedWorkfileInfo,
    PublishedWorkfileWrap,
    ActionSelectionData,
):
    register_json_type(_cls)

# Workfiles 'ActionItem' has the same name as loader 'ActionItem'
register_json_type(WorkfileActionItem, "WorkfileActionItem")

for _cls in (LoaderActionResult, WorkfileActionResult):
    register_json_type(
        _cls,
        to_data=lambda obj: obj.to_json_data(),
        from_data=_cls.from_json_data,
    )
