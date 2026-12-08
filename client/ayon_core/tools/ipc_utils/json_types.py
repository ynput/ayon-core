"""Register AYON tools objects that are passed via IPC as JSON."""
from __future__ import annotations

from ayon_core.ipc_communication import register_json_type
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
from ayon_core.pipeline.load import HeroVersionType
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
from ayon_core.tools.browser.abstract import (
    ActionItem as BrowserActionItem,
    LoadersGrouping,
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
from ayon_core.tools.sceneinventory.abstract import (
    ContainerItem,
    RepresentationInfo,
    VersionItem,
    InventoryActionItem,
    InventoryActionResult,
    SwitchLoaderItem,
)
from ayon_core.tools.workfiles.abstract import (
    WorkareaFilepathResult,
    PublishedWorkfileWrap,
    ActionSelectionData,
    ActionItem as WorkfileActionItem,
)


def register_tools_json_types() -> None:
    """Register types of AYON tools objects for IPC JSON encoding.

    Must be called in both processes. Can be called multiple times.

    """
    # Base types
    register_json_type(
        IconBase, from_data=get_icon_def_from_data
    )
    register_json_type(
        AbstractAttrDef,
        to_data=lambda obj: obj.serialize(),
        from_data=deserialize_attr_def,
    )
    for cls in (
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
        # Scene inventory
        ContainerItem,
        RepresentationInfo,
        VersionItem,
        InventoryActionItem,
        InventoryActionResult,
        SwitchLoaderItem,
    ):
        register_json_type(cls)

    # Version used to update containers to hero version
    register_json_type(
        HeroVersionType,
        to_data=lambda obj: {"version": obj.version},
        from_data=lambda data: HeroVersionType(data["version"]),
    )

    # Workfiles 'ActionItem' has the same name as loader 'ActionItem'
    register_json_type(WorkfileActionItem, "WorkfileActionItem")
    # Browser
    register_json_type(BrowserActionItem, "BrowserActionItem")
    register_json_type(
        LoadersGrouping,
        to_data=lambda obj: {"value": obj.value},
        from_data=lambda data: LoadersGrouping(data["value"]),
    )

    for cls in (LoaderActionResult, WorkfileActionResult):
        register_json_type(
            cls,
            to_data=lambda obj: obj.to_json_data(),
            from_data=cls.from_json_data,
        )
