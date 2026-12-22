from __future__ import annotations

import warnings
from typing import Any

from ayon_core.lib import Logger, TemplateUnsolved

from .constants import (
    PRODUCT_NAME_ALLOWED_SYMBOLS,
    DEFAULT_PRODUCT_TEMPLATE,
    PRE_CREATE_THUMBNAIL_KEY,
    DEFAULT_VARIANT_VALUE,
)
from .exceptions import (
    UnavailableSharedData,
    ImmutableKeyError,
    HostMissRequiredMethod,
    ConvertorsOperationFailed,
    ConvertorsFindFailed,
    ConvertorsConversionFailed,
    CreatorError,
    CreatorsCreateFailed,
    CreatorsCollectionFailed,
    CreatorsSaveFailed,
    CreatorsRemoveFailed,
    CreatorsOperationFailed,
    TaskNotSetError,
)
from .structures import (
    ParentFlags,
    ProductTypeItem,
    ButtonCallbackInfo,
    CreatedInstance,
    ConvertorItem,
    AttributeValues,
    CreatorAttributeValues,
    PublishAttributeValues,
    PublishAttributes,
    InstanceContextInfo,
)
from .utils import (
    get_last_versions_for_instances,
    get_next_versions_for_instances,
)

from .product_name import (
    get_product_name,
    get_product_name_template,
)

from .creator_plugins import (
    BaseCreator,
    Creator,
    AutoCreator,
    HiddenCreator,

    discover_creator_plugins,
    register_creator_plugin,
    deregister_creator_plugin,
    register_creator_plugin_path,
    deregister_creator_plugin_path,

    cache_and_get_instances,
)

from .context import CreateContext


__all__ = (
    "PRODUCT_NAME_ALLOWED_SYMBOLS",
    "DEFAULT_PRODUCT_TEMPLATE",
    "PRE_CREATE_THUMBNAIL_KEY",
    "DEFAULT_VARIANT_VALUE",

    "UnavailableSharedData",
    "ImmutableKeyError",
    "HostMissRequiredMethod",
    "ConvertorsOperationFailed",
    "ConvertorsFindFailed",
    "ConvertorsConversionFailed",
    "CreatorError",
    "CreatorsCreateFailed",
    "CreatorsCollectionFailed",
    "CreatorsSaveFailed",
    "CreatorsRemoveFailed",
    "CreatorsOperationFailed",
    "TaskNotSetError",

    "ParentFlags",
    "ProductTypeItem",
    "ButtonCallbackInfo",
    "CreatedInstance",
    "ConvertorItem",
    "AttributeValues",
    "CreatorAttributeValues",
    "PublishAttributeValues",
    "PublishAttributes",
    "InstanceContextInfo",

    "get_last_versions_for_instances",
    "get_next_versions_for_instances",

    "get_product_name",
    "get_product_name_template",

    "CreatorError",

    "BaseCreator",
    "Creator",
    "AutoCreator",
    "HiddenCreator",

    "discover_creator_plugins",
    "register_creator_plugin",
    "deregister_creator_plugin",
    "register_creator_plugin_path",
    "deregister_creator_plugin_path",

    "cache_and_get_instances",

    "CreateContext",
)


def __getattr__(name: str) -> Any:
    if name == "TemplateFillError":
        # TODO remove after 2027/03/16 (deprecated since 2026/12/16)
        msg = (
            "'ayon_core.pipeline.create.TemplateFillError' is deprecated."
            " Please use 'ayon_core.lib.TemplateUnsolved' instead."
        )
        Logger.get_logger(__name__).warning(msg)
        warnings.warn(msg, DeprecationWarning, stacklevel=2)
        return TemplateUnsolved
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
