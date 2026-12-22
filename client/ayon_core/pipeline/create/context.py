from __future__ import annotations

import os
import sys
import copy
import logging
import traceback
import collections
import enum
import inspect
from contextlib import contextmanager
import typing
from typing import Iterable, Any, Callable, Generator
from warnings import warn

import pyblish.logic
import pyblish.api
import ayon_api

from ayon_core.settings import get_project_settings
from ayon_core.lib import (
    is_func_signature_supported,
    TrackDictChangesItem,
    ButtonDef,
    Logger,
)

from ayon_core.lib.events import QueuedEventSystem
from ayon_core.lib.attribute_definitions import get_default_values
from ayon_core.host import IWorkfileHost, IPublishHost
from ayon_core.pipeline import Anatomy
from ayon_core.pipeline.template_data import get_template_data
from ayon_core.pipeline.plugin_discover import DiscoverResult

from .exceptions import (
    CreatorError,
    CreatorsCreateFailed,
    CreatorsCollectionFailed,
    CreatorsSaveFailed,
    CreatorsRemoveFailed,
    ConvertorsFindFailed,
    ConvertorsConversionFailed,
    UnavailableSharedData,
    HostMissRequiredMethod,
)
from .structures import (
    ButtonCallbackInfo,
    PublishAttributes,
    ConvertorItem,
    InstanceContextInfo,
    ParentFlags,
)
from .creator_plugins import (
    Creator,
    AutoCreator,
    discover_create_plugins,
)
if typing.TYPE_CHECKING:
    from types import TracebackType

    from ayon_core.lib import AbstractAttrDef
    from ayon_core.lib.events import EventCallback, Event
    from ayon_core.host import AbstractHost
    from ayon_core.pipeline.publish.typing import (
        PublishPluginType,
        AYONPublishPluginType,
    )

    from .structures import CreatedInstance
    from .creator_plugins import BaseCreator, ProductConvertorPlugin

    ExcInfoType = tuple[type[BaseException], BaseException, TracebackType]
    EntityType = dict[str, Any] | None


# Import of functions and classes that were moved to different file
# TODO Should be removed in future release - Added 24/08/28, 0.4.3-dev.1
from .exceptions import (
    ImmutableKeyError,  # noqa: F401
    CreatorsOperationFailed,  # noqa: F401
    ConvertorsOperationFailed,  # noqa: F401
)
from .structures import (
    AttributeValues,  # noqa: F401
    CreatorAttributeValues,  # noqa: F401
    PublishAttributeValues,  # noqa: F401
)

# Changes of instances and context are send as tuple of 2 information
UpdateData = collections.namedtuple("UpdateData", ["instance", "changes"])


class _NotSet(enum.Enum):
    """Sentinel for values that were not resolved yet."""
    NOT_SET = enum.auto()


_NOT_SET = _NotSet.NOT_SET

INSTANCE_ADDED_TOPIC = "instances.added"
INSTANCE_REMOVED_TOPIC = "instances.removed"
VALUE_CHANGED_TOPIC = "values.changed"
INSTANCE_REQUIREMENT_CHANGED_TOPIC = "instance.requirement.changed"
INSTANCE_PARENT_CHANGED_TOPIC = "instance.parent.changed"
PRE_CREATE_ATTR_DEFS_CHANGED_TOPIC = "pre.create.attr.defs.changed"
CREATE_ATTR_DEFS_CHANGED_TOPIC = "create.attr.defs.changed"
PUBLISH_ATTR_DEFS_CHANGED_TOPIC = "publish.attr.defs.changed"


def prepare_failed_convertor_operation_info(
    identifier: str, exc_info: ExcInfoType
) -> dict[str, str]:
    exc_type, exc_value, exc_traceback = exc_info
    formatted_traceback = "".join(traceback.format_exception(
        exc_type, exc_value, exc_traceback
    ))

    return {
        "convertor_identifier": identifier,
        "message": str(exc_value),
        "traceback": formatted_traceback
    }


def prepare_failed_creator_operation_info(
    identifier: str,
    label: str,
    exc_info: ExcInfoType,
    add_traceback: bool = True,
) -> dict[str, str | None]:
    formatted_traceback = None
    exc_type, exc_value, exc_traceback = exc_info
    if add_traceback:
        formatted_traceback = "".join(traceback.format_exception(
            exc_type, exc_value, exc_traceback
        ))

    return {
        "creator_identifier": identifier,
        "creator_label": label,
        "message": str(exc_value),
        "traceback": formatted_traceback
    }


class BulkInfo:
    def __init__(self) -> None:
        self._count: int = 0
        self._data: list[Any] = []
        self._sender: str | None = None

    def __bool__(self) -> bool:
        return self._count == 0

    def get_sender(self) -> str | None:
        return self._sender

    def set_sender(self, sender: str | None) -> None:
        if sender is not None:
            self._sender = sender

    def increase(self) -> None:
        self._count += 1

    def decrease(self) -> None:
        self._count -= 1

    def append(self, item: Any) -> None:
        self._data.append(item)

    def get_data(self) -> list[Any]:
        """Use this method for read-only."""
        return self._data

    def pop_data(self) -> list[Any]:
        data, self._data = self._data, []
        self._sender = None
        return data


class CreateContext:
    """Context of instance creation.

    Context itself also can store data related to whole creation (workfile).
    - those are mainly for Context publish plugins

    Args:
        host (IPublishHost): Host implementation which handles implementation
            and global metadata.
        headless (bool): Context is created out of UI (Current not used).
        reset (bool): Reset context on initialization.
        discover_publish_plugins (bool): Discover publish plugins during reset
            phase.

    """
    def __init__(
        self,
        host: IPublishHost,
        headless: bool = False,
        reset: bool = True,
        discover_publish_plugins: bool = True,
    ) -> None:
        self.host = host

        # Prepare attribute for logger (Created on demand in `log` property)
        self._log = Logger.get_logger(self.__class__.__name__)
        self._event_hub = QueuedEventSystem()

        # Publish context plugins attributes and it's values
        self._publish_attributes = PublishAttributes(self, {})
        self._original_context_data = {}

        # Validate host implementation
        # - defines if context is capable of handling context data
        host_is_valid = True
        missing_methods = self.get_host_misssing_methods(host)
        if missing_methods:
            host_is_valid = False
            joined_methods = ", ".join(
                [f'"{name}"' for name in missing_methods]
            )
            self.log.warning(
                "Host miss required methods to be able use creation."
                f" Missing methods: {joined_methods}"
            )

        self._current_project_name: str | None = None
        self._current_folder_path: str | None = None
        self._current_task_name: str | None = None
        self._current_workfile_path: str | None = None
        self._current_project_settings: dict[str, Any] | None = None

        self._current_project_entity: EntityType | _NotSet = _NOT_SET
        self._current_folder_entity: EntityType | _NotSet = _NOT_SET
        self._current_task_entity: EntityType | _NotSet = _NOT_SET
        self._current_task_type: str | None | _NotSet = _NOT_SET

        self._current_project_anatomy: Anatomy | None = None

        self._host_is_valid: bool = host_is_valid
        # Currently unused variable
        self.headless: bool = headless

        # Instances by their ID
        self._instances_by_id: dict[str, CreatedInstance] = {}

        self.creator_discover_result: DiscoverResult | None = None
        self.convertor_discover_result: DiscoverResult | None = None
        # Discovered creators
        self.creators: dict[str, BaseCreator] = {}
        # Prepare categories of creators
        self.autocreators: dict[str, AutoCreator] = {}
        # Manual creators
        self.manual_creators: dict[str, Creator] = {}
        # Creators that are disabled
        self.disabled_creators: dict[str, BaseCreator] = {}

        self.convertors_plugins: dict[str, ProductConvertorPlugin] = {}
        self.convertor_items_by_id: dict[str, ConvertorItem] = {}

        self.publish_discover_result: DiscoverResult | None = None
        self.publish_plugins_mismatch_targets: list[PublishPluginType] = []
        self.publish_plugins: list[PublishPluginType] = []
        self.plugins_with_defs: list[AYONPublishPluginType] = []

        # Helpers for validating context of collected instances
        #   - they can be validation for multiple instances at one time
        #       using context manager which will trigger validation
        #       after leaving of last context manager scope
        self._bulk_info: dict[str, BulkInfo] = {
            # Added instances
            "add": BulkInfo(),
            # Removed instances
            "remove": BulkInfo(),
            # Change values of instances or create context
            "change": BulkInfo(),
            # Pre create attribute definitions changed
            "pre_create_attrs_change": BulkInfo(),
            # Create attribute definitions changed
            "create_attrs_change": BulkInfo(),
            # Publish attribute definitions changed
            "publish_attrs_change": BulkInfo(),
            # Instance requirement changed
            # - right now used only for 'mandatory' but can be extended
            #   in future
            "requirement_change": BulkInfo(),
            # Instance parent changed
            "parent_change": BulkInfo(),
        }
        self._bulk_order: list[str] = []

        # Shared data across creators during collection phase
        self._collection_shared_data: dict[str, Any] | None = None

        # Entities cache
        self._folder_entities_by_path: dict[str, EntityType] = {}
        self._task_entities_by_id: dict[str, EntityType] = {}
        self._task_ids_by_folder_path: dict[str, set[str]] = {}
        self._task_names_by_folder_path: dict[str, set[str]] = {}

        self.thumbnail_paths_by_instance_id: dict[str, str] = {}

        # Trigger reset if was enabled
        if reset:
            self.reset(discover_publish_plugins)

    @property
    def instances(self) -> Iterable[CreatedInstance]:
        return self._instances_by_id.values()

    @property
    def instances_by_id(self) -> dict[str, CreatedInstance]:
        return self._instances_by_id

    @property
    def publish_attributes(self) -> PublishAttributes:
        """Access to global publish attributes."""
        return self._publish_attributes

    def get_instance_by_id(
        self, instance_id: str
    ) -> CreatedInstance | None:
        """Receive instance by id.

        Args:
            instance_id (str): Instance id.

        Returns:
            CreatedInstance | None: Instance or None if instance with
                given id is not available.

        """
        return self._instances_by_id.get(instance_id)

    def get_sorted_creators(
        self, identifiers: Iterable[str] | None = None
    ) -> list[BaseCreator]:
        """Sorted creators by 'order' attribute.

        Args:
            identifiers (Iterable[str] | None): Filter creators by
                identifiers. All creators are returned if 'None' is passed.

        Returns:
            list[BaseCreator]: Sorted creator plugins by 'order' value.

        """
        if identifiers is not None:
            identifiers = set(identifiers)
            creators = [
                creator
                for identifier, creator in self.creators.items()
                if identifier in identifiers
            ]
        else:
            creators = self.creators.values()

        return sorted(
            creators, key=lambda creator: creator.order
        )

    @property
    def sorted_creators(self) -> list[BaseCreator]:
        """Sorted creators by 'order' attribute.

        Returns:
            list[BaseCreator]: Sorted creator plugins by 'order' value.

        """
        return self.get_sorted_creators()

    @property
    def sorted_autocreators(self) -> list[AutoCreator]:
        """Sorted auto-creators by 'order' attribute.

        Returns:
            list[AutoCreator]: Sorted plugins by 'order' value.

        """
        return sorted(
            self.autocreators.values(), key=lambda creator: creator.order
        )

    @classmethod
    def get_host_misssing_methods(cls, host: AbstractHost) -> set[str]:
        """Collect missing methods from host.

        Args:
            host(AbstractHost): Host implementaion.

        """
        missing = set(
            IPublishHost.get_missing_publish_methods(host)
        )
        return missing

    @property
    def host_is_valid(self) -> bool:
        """Is host valid for creation."""
        return self._host_is_valid

    @property
    def host_name(self) -> str:
        if hasattr(self.host, "name"):
            return self.host.name
        return os.environ["AYON_HOST_NAME"]

    def get_current_project_name(self) -> str | None:
        """Project name which was used as current context on context reset.

        Returns:
            str | None: Project name.

        """
        return self._current_project_name

    def get_current_folder_path(self) -> str | None:
        """Folder path which was used as current context on context reset.

        Returns:
            str | None: Folder path.

        """
        return self._current_folder_path

    def get_current_task_name(self) -> str | None:
        """Task name which was used as current context on context reset.

        Returns:
            str | None: Task name.

        """
        return self._current_task_name

    def get_current_task_type(self) -> str | None:
        """Task type which was used as current context on context reset.

        Returns:
            str | None: Task type.

        """
        if self._current_task_type is _NOT_SET:
            task_type = None
            task_entity = self.get_current_task_entity()
            if task_entity:
                task_type = task_entity["taskType"]
            self._current_task_type = task_type
        return self._current_task_type

    def get_current_project_entity(self) -> dict[str, Any] | None:
        """Project entity for current context project.

        Returns:
            dict[str, Any] | None: Folder entity.

        """
        if self._current_project_entity is not _NOT_SET:
            return copy.deepcopy(self._current_project_entity)
        project_entity = None
        project_name = self.get_current_project_name()
        if project_name:
            project_entity = ayon_api.get_project(project_name)
        self._current_project_entity = project_entity
        return copy.deepcopy(self._current_project_entity)

    def get_current_folder_entity(self) -> dict[str, Any] | None:
        """Folder entity for current context folder.

        Returns:
            dict[str, Any] | None: Folder entity.

        """
        if self._current_folder_entity is not _NOT_SET:
            return copy.deepcopy(self._current_folder_entity)

        folder_path = self.get_current_folder_path()
        self._current_folder_entity = self.get_folder_entity(folder_path)
        return copy.deepcopy(self._current_folder_entity)

    def get_current_task_entity(self) -> dict[str, Any] | None:
        """Task entity for current context task.

        Returns:
            dict[str, Any] | None: Task entity.

        """
        if self._current_task_entity is not _NOT_SET:
            return copy.deepcopy(self._current_task_entity)

        folder_path = self.get_current_folder_path()
        task_name = self.get_current_task_name()
        self._current_task_entity = self.get_task_entity(
            folder_path, task_name
        )
        return copy.deepcopy(self._current_task_entity)

    def get_current_workfile_path(self) -> str | None:
        """Workfile path which was opened on context reset.

        Returns:
            str | None: Workfile path.

        """
        return self._current_workfile_path

    def get_current_project_anatomy(self) -> Anatomy:
        """Project anatomy for current project.

        Returns:
            Anatomy: Anatomy object ready to be used.

        """
        if self._current_project_anatomy is None:
            self._current_project_anatomy = Anatomy(
                self._current_project_name,
                project_entity=self.get_current_project_entity(),
            )
        return self._current_project_anatomy

    def get_current_project_settings(self) -> dict[str, Any]:
        if self._current_project_settings is None:
            self._current_project_settings = get_project_settings(
                self.get_current_project_name())
        return self._current_project_settings

    def get_template_data(
        self, folder_path: str | None, task_name: str | None
    ) -> dict[str, Any]:
        """Prepare template data for given context.

        Method is using cached entities and settings to prepare template data.

        Args:
            folder_path (str | None): Folder path.
            task_name (str | None): Task name.

        Returns:
            dict[str, Any]: Template data.

        """
        project_entity = self.get_current_project_entity()
        folder_entity = task_entity = None
        if folder_path:
            folder_entity = self.get_folder_entity(folder_path)
            if task_name and folder_entity:
                task_entity = self.get_task_entity(folder_path, task_name)

        return get_template_data(
            project_entity,
            folder_entity,
            task_entity,
            host_name=self.host_name,
            settings=self.get_current_project_settings(),
        )

    @property
    def context_has_changed(self) -> bool:
        """Host context has changed.

        As context is used project, folder, task name and workfile path if
        host does support workfiles.

        Returns:
            bool: Context changed.

        """
        project_name, folder_path, task_name, workfile_path = (
            self._get_current_host_context()
        )
        return (
            self._current_project_name != project_name
            or self._current_folder_path != folder_path
            or self._current_task_name != task_name
            or self._current_workfile_path != workfile_path
        )

    project_name: str = property(get_current_project_name)
    project_anatomy: Anatomy = property(get_current_project_anatomy)

    @property
    def log(self) -> logging.Logger:
        return self._log

    def reset(self, discover_publish_plugins: bool = True) -> None:
        """Reset context with all plugins and instances.

        All changes will be lost if were not saved explicitely.
        """

        self.reset_preparation()

        self.reset_current_context()
        self.reset_plugins(discover_publish_plugins)
        self.reset_context_data()

        with self.bulk_add_instances():
            self.reset_instances()
            self.find_convertor_items()
            self.execute_autocreators()

        self.reset_finalization()

    def refresh_thumbnails(self) -> None:
        """Cleanup thumbnail paths.

        Remove all thumbnail filepaths that are empty or lead to files which
        does not exist or of instances that are not available anymore.
        """

        invalid = set()
        for instance_id, path in self.thumbnail_paths_by_instance_id.items():
            instance_available = True
            if instance_id is not None:
                instance_available = instance_id in self._instances_by_id

            if (
                not instance_available
                or not path
                or not os.path.exists(path)
            ):
                invalid.add(instance_id)

        for instance_id in invalid:
            self.thumbnail_paths_by_instance_id.pop(instance_id)

    def reset_preparation(self) -> None:
        """Prepare attributes that must be prepared/cleaned before reset."""

        # Give ability to store shared data for collection phase
        self._collection_shared_data = {}

        self._folder_entities_by_path = {}
        self._task_entities_by_id = {}

        self._task_ids_by_folder_path = {}
        self._task_names_by_folder_path = {}

        self._event_hub.clear_callbacks()

    def reset_finalization(self) -> None:
        """Cleanup of attributes after reset."""

        # Stop access to collection shared data
        self._collection_shared_data = None
        self.refresh_thumbnails()

    def _get_current_host_context(
        self
    ) -> tuple[str | None, str | None, str | None, str | None]:
        project_name = folder_path = task_name = workfile_path = None
        if hasattr(self.host, "get_current_context"):
            host_context = self.host.get_current_context()
            if host_context:
                project_name = host_context.get("project_name")
                folder_path = host_context.get("folder_path")
                task_name = host_context.get("task_name")

        if isinstance(self.host, IWorkfileHost):
            workfile_path = self.host.get_current_workfile()

        return project_name, folder_path, task_name, workfile_path

    def reset_current_context(self) -> None:
        """Refresh current context.

        Reset is based on optional host implementation of `get_current_context`
        function.

        Some hosts have ability to change context file without using workfiles
        tool but that change is not propagated to 'os.environ'.

        Todos:
            UI: Current context should be also checked on save - compare
                initial values vs. current values.
            Related to UI checks: Current workfile can be also considered
                as current context information as that's where the metadata
                are stored. We should store the workfile (if is available) too.
        """

        project_name, folder_path, task_name, workfile_path = (
            self._get_current_host_context()
        )

        self._current_project_name = project_name
        self._current_folder_path = folder_path
        self._current_task_name = task_name
        self._current_workfile_path = workfile_path

        self._current_project_entity = _NOT_SET
        self._current_folder_entity = _NOT_SET
        self._current_task_entity = _NOT_SET
        self._current_task_type = _NOT_SET

        self._current_project_anatomy = None
        self._current_project_settings = None

    def reset_plugins(self, discover_publish_plugins: bool = True) -> None:
        """Reload plugins.

        Reloads creators from preregistered paths and can load publish plugins
        if it's enabled on context.
        """

        self._reset_publish_plugins(discover_publish_plugins)
        create_result, convertor_result = discover_create_plugins()
        self._reset_creator_plugins(create_result)
        self._reset_convertor_plugins(convertor_result)

    def _reset_publish_plugins(self, discover_publish_plugins: bool) -> None:
        from ayon_core.pipeline import AYONPyblishPluginMixin
        from ayon_core.pipeline.publish import (
            publish_plugins_discover
        )

        discover_result = DiscoverResult(pyblish.api.Plugin)
        plugins_with_defs = []
        plugins_by_targets = []
        plugins_mismatch_targets = []
        if discover_publish_plugins:
            discover_result = publish_plugins_discover()
            publish_plugins = discover_result.plugins

            targets = set(pyblish.logic.registered_targets())
            targets.add("default")
            plugins_by_targets = pyblish.logic.plugins_by_targets(
                publish_plugins, list(targets)
            )

            # Collect plugins that can have attribute definitions
            for plugin in publish_plugins:
                if AYONPyblishPluginMixin in inspect.getmro(plugin):
                    plugins_with_defs.append(plugin)

            plugins_by_targets_set = set(plugins_by_targets)
            plugins_mismatch_targets = [
                plugin
                for plugin in publish_plugins
                if plugin not in plugins_by_targets_set
            ]

        # Register create context callbacks
        for plugin in plugins_with_defs:
            if not inspect.ismethod(plugin.register_create_context_callbacks):
                self.log.warning(
                    f"Plugin {plugin.__name__} does not have"
                    f" 'register_create_context_callbacks'"
                    f" defined as class method."
                )
                continue
            try:
                plugin.register_create_context_callbacks(self)
            except Exception:
                self.log.error(
                    f"Failed to register callbacks for plugin"
                    f" {plugin.__name__}.",
                    exc_info=True
                )

        self.publish_plugins_mismatch_targets = plugins_mismatch_targets
        self.publish_discover_result = discover_result
        self.publish_plugins = plugins_by_targets
        self.plugins_with_defs = plugins_with_defs

    def _reset_creator_plugins(self, discover_report: DiscoverResult) -> None:
        # Prepare settings
        project_settings = self.get_current_project_settings()

        # Discover and prepare creators
        creators = {}
        disabled_creators = {}
        autocreators = {}
        manual_creators = {}
        self.creator_discover_result = discover_report
        for creator_class in discover_report.abstract_plugins:
            self.log.debug(
                "Skipping abstract Creator '%s'",
                str(creator_class)
            )

        for creator_class in discover_report.plugins:
            creator_identifier = creator_class.identifier
            if creator_identifier in creators:
                self.log.warning(
                    "Duplicate Creator identifier: '%s'. Using first Creator "
                    "and skipping: %s", creator_identifier, creator_class
                )
                continue

            # Filter by host name
            if (
                creator_class.host_name
                and creator_class.host_name != self.host_name
            ):
                self.log.info(
                    f'Creator\'s host name "{creator_class.host_name}"'
                    f' is not supported for current host "{self.host_name}"'
                )
                continue

            # TODO report initialization error
            try:
                creator = creator_class(project_settings, self, self.headless)
            except Exception:
                self.log.error(
                    f"Failed to initialize plugin: {creator_class}",
                    exc_info=True
                )
                continue

            if not creator.product_base_type:
                message = (
                    f"Provided creator {creator!r} doesn't have "
                    "product base type attribute defined. This will be "
                    "required in future."
                )
                warn(
                    message,
                    DeprecationWarning,
                    stacklevel=2
                )
                self.log.warning(message)

            if not creator.enabled:
                disabled_creators[creator_identifier] = creator
                continue
            creators[creator_identifier] = creator
            if isinstance(creator, AutoCreator):
                autocreators[creator_identifier] = creator
            elif isinstance(creator, Creator):
                manual_creators[creator_identifier] = creator

        self.autocreators = autocreators
        self.manual_creators = manual_creators

        self.creators = creators
        self.disabled_creators = disabled_creators

    def _reset_convertor_plugins(
        self, discover_report: DiscoverResult
    ) -> None:
        convertors_plugins = {}
        self.convertor_discover_result = discover_report
        for convertor_class in discover_report.plugins:
            convertor_identifier = convertor_class.identifier
            if convertor_identifier in convertors_plugins:
                self.log.warning((
                    "Duplicated Converter identifier. "
                    "Using first and skipping following"
                ))
                continue

            convertors_plugins[convertor_identifier] = convertor_class(self)

        self.convertors_plugins = convertors_plugins

    def reset_context_data(self) -> None:
        """Reload context data using host implementation.

        These data are not related to any instance but may be needed for whole
        publishing.
        """
        if not self.host_is_valid:
            self._original_context_data = {}
            self._publish_attributes = PublishAttributes(self, {})
            return

        original_data = self.host.get_context_data() or {}
        self._original_context_data = copy.deepcopy(original_data)

        publish_attributes = original_data.get("publish_attributes") or {}

        self._publish_attributes = PublishAttributes(
            self, publish_attributes
        )

        for plugin in self.plugins_with_defs:
            if is_func_signature_supported(
                plugin.convert_attribute_values, self, None
            ):
                plugin.convert_attribute_values(self, None)

            elif not plugin.__instanceEnabled__:
                output = plugin.convert_attribute_values(publish_attributes)
                if output:
                    self._publish_attributes.update(output)

        for plugin in self.plugins_with_defs:
            try:
                attr_defs = plugin.get_attr_defs_for_context(self)
            except Exception:
                self.log.error(
                    "Failed to get attribute definitions"
                    f" from plugin '{plugin.__name__}'.",
                    exc_info=True
                )
                continue

            if not attr_defs:
                continue
            self._publish_attributes.set_publish_plugin_attr_defs(
                plugin.__name__, attr_defs
            )

    def trigger_pre_create_button_callback(
        self, identifier: str, button_name: str
    ) -> None:
        """Trigger pre-create button callback.

        Args:
            identifier (str): Creator identifier.
            button_name (str): Button name.

        Raises:
            ValueError if create plugin was not found, does not support
                pre-create attributes, or button was not found.

        """
        create_plugin = self.creators.get(identifier)
        if create_plugin is None:
            return

        if not hasattr(create_plugin, "get_pre_create_attr_defs"):
            return

        pre_create_attributes = create_plugin.get_pre_create_attr_defs()
        for attr_def in pre_create_attributes:
            if attr_def.key == button_name:
                attr_def.trigger()
                return

    def trigger_create_button_callback(
        self,
        button_name: str,
        instance_ids: list[str],
        *,
        identifier: str | None = None,
    ) -> None:
        """Trigger pre-create button callback.

        Args:
            button_name (str): Button name.
            instance_ids (list[str]): List of instance ids for which
                the button will be triggered. The button will be triggered
                only for instances that have the button.
            identifier (str | None): Creator identifier. If None,
                the button will be triggered for all creators.

        """
        info_by_identifier = {}
        for instance_id in instance_ids:
            instance = self.instances_by_id.get(instance_id)
            if instance is None:
                continue

            plugin_id = instance.creator_identifier
            if identifier is not None and plugin_id != identifier:
                continue

            attr_def = instance.creator_attributes.get_attr_def(button_name)
            if not isinstance(attr_def, ButtonDef):
                continue

            info = info_by_identifier.get(plugin_id)
            if info is None:
                info = {
                    "attr_def": attr_def,
                    "instance_ids": []
                }
                info_by_identifier[plugin_id] = info

            info["instance_ids"].append(instance_id)

        for info in info_by_identifier.values():
            attr_def = info["attr_def"]

            callback_info = ButtonCallbackInfo(
                create_context=self,
                instance_ids=info["instance_ids"],
            )
            callback = attr_def.get_callback()
            if is_func_signature_supported(callback, callback_info):
                callback(callback_info)
            else:
                callback()

    def trigger_publish_button_callback(
        self,
        plugin_name: str,
        button_name: str,
        instance_ids: list[str | None],
    ) -> None:
        """Trigger the publish plugin button callback.

        Args:
            plugin_name (str): Plugin name.
            button_name (str): Button name.
            instance_ids (list[str | None]): List of instance ids for which
                the button will be triggered. The button will be triggered
                only for instances that have the button. 'None' is used for
                context selection.

        """
        filtered_instance_ids = []
        attr_def = None
        for instance_id in instance_ids:
            if instance_id is None:
                publish_attributes = self.publish_attributes
            else:
                instance = self.get_instance_by_id(instance_id)
                if instance is None:
                    continue
                publish_attributes = instance.publish_attributes

            plugin_attributes = publish_attributes.get(plugin_name)
            if not plugin_attributes:
                continue

            _attr_def = plugin_attributes.get_attr_def(button_name)
            if not isinstance(_attr_def, ButtonDef):
                continue

            if attr_def is None:
                attr_def = _attr_def

            filtered_instance_ids.append(instance_id)

        if attr_def is None:
            return

        info = ButtonCallbackInfo(
            create_context=self,
            instance_ids=filtered_instance_ids,
        )
        callback = attr_def.get_callback()
        if is_func_signature_supported(callback, info):
            callback(info)
        else:
            callback()

    def add_instances_added_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback for added instances.

        Event is triggered when instances are already available in context
            and have set create/publish attribute definitions.

        Data structure of event:

            ```python
            {
                "instances": [CreatedInstance, ...],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                instances are added to context.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(INSTANCE_ADDED_TOPIC, callback)

    def add_instances_removed_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback for removed instances.

        Event is triggered when instances are already removed from context.

        Data structure of event:

            ```python
            {
                "instances": [CreatedInstance, ...],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                instances are removed from context.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(INSTANCE_REMOVED_TOPIC, callback)

    def add_value_changed_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback to listen value changes.

        Event is triggered when any value changes on any instance or
            context data.

        Data structure of event:

            ```python
            {
                "changes": [
                    {
                        "instance": CreatedInstance,
                        "changes": {
                            "folderPath": "/new/folder/path",
                            "creator_attributes": {
                                "attr_1": "value_1"
                            }
                        }
                    }
                ],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                value changed.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(VALUE_CHANGED_TOPIC, callback)

    def add_pre_create_attr_defs_change_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback to listen pre-create attribute changes.

        Create plugin can trigger refresh of pre-create attributes. Usage of
            this event is mainly for publisher UI.

        Data structure of event:

            ```python
            {
                "identifiers": ["create_plugin_identifier"],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                pre-create attributes should be refreshed.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(
            PRE_CREATE_ATTR_DEFS_CHANGED_TOPIC, callback
        )

    def add_create_attr_defs_change_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback to listen create attribute changes.

        Create plugin changed attribute definitions of instance.

        Data structure of event:

            ```python
            {
                "instances": [CreatedInstance, ...],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                create attributes changed.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(
            CREATE_ATTR_DEFS_CHANGED_TOPIC, callback
        )

    def add_publish_attr_defs_change_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback to listen publish attribute changes.

        Publish plugin changed attribute definitions of instance of context.

        Data structure of event:

            ```python
            {
                "instance_changes": {
                    None: {
                        "instance": None,
                        "plugin_names": {"PluginA"},
                    }
                    "<instance_id>": {
                        "instance": CreatedInstance,
                        "plugin_names": {"PluginB", "PluginC"},
                    }
                },
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                publish attributes changed.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(
            PUBLISH_ATTR_DEFS_CHANGED_TOPIC, callback
        )

    def add_instance_requirement_change_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback to listen to instance requirement changes.

        Instance changed requirement of active state.

        Data structure of event:

            ```python
            {
                "instances": [CreatedInstance, ...],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                instance requirement changed.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(
            INSTANCE_REQUIREMENT_CHANGED_TOPIC, callback
        )

    def add_instance_parent_change_callback(
        self, callback: Callable
    ) -> EventCallback:
        """Register callback to listen to instance parent changes.

        Instance changed parent or parent flags.

        Data structure of event:

            ```python
            {
                "instances": [CreatedInstance, ...],
                "create_context": CreateContext
            }
            ```

        Args:
            callback (Callable): Callback function that will be called when
                instance requirement changed.

        Returns:
            EventCallback: Created callback object which can be used to
                stop listening.

        """
        return self._event_hub.add_callback(
            INSTANCE_PARENT_CHANGED_TOPIC, callback
        )

    def context_data_to_store(self) -> dict[str, Any]:
        """Data that should be stored by host function.

        The same data should be returned on loading.
        """
        return {
            "publish_attributes": self._publish_attributes.data_to_store()
        }

    def context_data_changes(self) -> TrackDictChangesItem:
        """Changes of attributes."""

        return TrackDictChangesItem(
            self._original_context_data, self.context_data_to_store()
        )

    def set_context_publish_plugin_attr_defs(
        self, plugin_name: str, attr_defs: list[AbstractAttrDef]
    ) -> None:
        """Set attribute definitions for CreateContext publish plugin.

        Args:
            plugin_name(str): Name of publish plugin.
            attr_defs(list[AbstractAttrDef]): Attribute definitions.

        """
        self.publish_attributes.set_publish_plugin_attr_defs(
            plugin_name, attr_defs
        )
        self.instance_publish_attr_defs_changed(
            None, plugin_name
        )

    def creator_adds_instance(self, instance: CreatedInstance) -> None:
        """Creator adds new instance to context.

        Instances should be added only from creators.

        Args:
            instance(CreatedInstance): Instance with prepared data from
                creator.

        TODO: Rename method to more suit.
        """
        # Add instance to instances list
        if instance.id in self._instances_by_id:
            self.log.warning(
                f"Instance with id {instance.id} is already added to context."
            )
            return

        self._instances_by_id[instance.id] = instance

        # Add instance to be validated inside 'bulk_add_instances'
        #   context manager if is inside bulk
        with self.bulk_add_instances() as bulk_info:
            bulk_info.append(instance)

    def _get_creator_in_create(self, identifier: str) -> BaseCreator:
        """Creator by identifier with unified error.

        Helper method to get creator by identifier with same error when creator
        is not available.

        Args:
            identifier (str): Identifier of creator plugin.

        Returns:
            BaseCreator: Creator found by identifier.

        Raises:
            CreatorError: When identifier is not known.

        """
        creator = self.creators.get(identifier)
        # Fake CreatorError (Could be maybe specific exception?)
        if creator is None:
            raise CreatorError(f"Creator {identifier} was not found")
        return creator

    def create(
        self,
        creator_identifier: str,
        variant: str,
        folder_entity: dict[str, Any] | None = None,
        task_entity: dict[str, Any] | None = None,
        pre_create_data: dict[str, Any] | None = None,
        active: bool | None = None,
        product_type: str | None = None,
    ) -> Any:
        """Trigger create of plugins with standartized arguments.

        Arguments 'folder_entity' and 'task_name' use current context as
        default values. If only 'task_entity' is provided it will be
        overridden by task name from current context. If 'task_name' is not
        provided when 'folder_entity' is, it is considered that task name is
        not specified, which can lead to error if product name template
        requires task name.

        Args:
            creator_identifier (str): Identifier of creator plugin.
            variant (str): Variant used for product name.
            folder_entity (dict[str, Any]): Folder entity which define context
                of creation (possible context of created instance/s).
            task_entity (dict[str, Any]): Task entity.
            pre_create_data (dict[str, Any]): Pre-create attribute values.
            active (bool | None): Whether the created instance defaults
                to be active or not.
            product_type (str): Specific product type to use.

        Returns:
            Any: Output of triggered creator's 'create' method.

        Raises:
            CreatorError: If creator was not found or folder is empty.

        """
        creator = self._get_creator_in_create(creator_identifier)

        project_name = self.project_name
        if folder_entity is None:
            folder_path = self.get_current_folder_path()
            folder_entity = ayon_api.get_folder_by_path(
                project_name, folder_path
            )
            if folder_entity is None:
                raise CreatorError(f"Folder '{folder_path}' was not found")

        if task_entity is None:
            current_task_name = self.get_current_task_name()
            if current_task_name:
                task_entity = ayon_api.get_task_by_name(
                    project_name, folder_entity["id"], current_task_name
                )

        # Handle not passed product type
        if product_type is None:
            for product_type_item in creator.get_product_type_items():
                product_type = product_type_item.product_type
                break
            else:
                product_type = creator.product_base_type

        if pre_create_data is None:
            pre_create_data = {}

        precreate_attr_defs = []
        # Hidden creators do not have or need the pre-create attributes.
        if isinstance(creator, Creator):
            precreate_attr_defs = creator.get_pre_create_attr_defs()

        # Create default values of precreate data
        _pre_create_data = get_default_values(precreate_attr_defs)
        # Update passed precreate data to default values
        # TODO validate types
        _pre_create_data.update(pre_create_data)

        project_entity = self.get_current_project_entity()
        args = (
            project_name,
            folder_entity,
            task_entity,
            variant,
            self.host_name,
        )
        kwargs = {
            # Backwards compatibility for 'project_entity' argument (24/07/08)
            "project_entity": project_entity,
            # Backwards compatibility for 'product_type' argument (26/01/19)
            "product_type": product_type,
        }
        for kwarg in ("product_type", "project_entity"):
            if not is_func_signature_supported(
                creator.get_product_name, *args, **kwargs
            ):
                kwargs.pop(kwarg)

        product_name = creator.get_product_name(*args, **kwargs)

        instance_data = {
            "folderPath": folder_entity["path"],
            "task": task_entity["name"] if task_entity else None,
            "productType": product_type,
            # Add product base type if supported. Fallback to
            #   older attribute 'product_type'
            "productBaseType": (
                creator.product_base_type or creator.product_type),
            "variant": variant
        }

        if active is not None:
            if not isinstance(active, bool):
                self.log.warning(
                    "CreateContext.create 'active' argument is not a bool. "
                    f"Converting {active} {type(active)} to bool.")
                active = bool(active)
            instance_data["active"] = active

        with self.bulk_add_instances():
            return creator.create(
                product_name,
                instance_data,
                _pre_create_data
            )

    def create_with_unified_error(
        self, identifier: str, *args: Any, **kwargs: Any
    ) -> Any:
        """Trigger create but raise only one error if anything fails.

        Added to raise unified exception. Capture any possible issues and
        reraise it with unified information.

        Args:
            identifier (str): Identifier of creator.
            *args: Arguments for create method.
            **kwargs: Keyword argument for create method.

        Raises:
            CreatorsCreateFailed: When creation fails due to any possible
                reason. If anything goes wrong this is only possible exception
                the method should raise.

        """
        result, fail_info = self._create_with_unified_error(
            identifier, None, *args, **kwargs
        )
        if fail_info is not None:
            raise CreatorsCreateFailed([fail_info])
        return result

    def creator_removed_instance(self, instance: CreatedInstance) -> None:
        """When creator removes instance context should be acknowledged.

        If creator removes instance context should know about it to avoid
        possible issues in the session.

        Args:
            instance (CreatedInstance): Object of instance which was removed
                from scene metadata.
        """

        self._remove_instances([instance])

    def add_convertor_item(
        self, convertor_identifier: str, label: str
    ) -> None:
        self.convertor_items_by_id[convertor_identifier] = ConvertorItem(
            convertor_identifier, label
        )

    def remove_convertor_item(self, convertor_identifier: str) -> None:
        self.convertor_items_by_id.pop(convertor_identifier, None)

    @contextmanager
    def bulk_add_instances(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context("add", sender) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_instances_collection(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        """DEPRECATED use 'bulk_add_instances' instead."""
        warn(
            "Used deprecated 'bulk_instances_collection'."
            " Use 'bulk_add_instances' instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        with self.bulk_add_instances(sender) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_remove_instances(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context("remove", sender) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_value_changes(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context("change", sender) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_pre_create_attr_defs_change(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context(
            "pre_create_attrs_change", sender
        ) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_create_attr_defs_change(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context(
            "create_attrs_change", sender
        ) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_instance_requirement_change(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context(
            "requirement_change", sender
        ) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_instance_parent_change(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context(
            "parent_change", sender
        ) as bulk_info:
            yield bulk_info

    @contextmanager
    def bulk_publish_attr_defs_change(
        self, sender: str | None = None
    ) -> Generator[BulkInfo, None, None]:
        with self._bulk_context("publish_attrs_change", sender) as bulk_info:
            yield bulk_info

    # --- instance change callbacks ---
    def create_plugin_pre_create_attr_defs_changed(
        self, identifier: str
    ) -> None:
        """Create plugin pre-create attributes changed.

        Triggered by 'Creator'.

        Args:
            identifier (str): Create plugin identifier.

        """
        with self.bulk_pre_create_attr_defs_change() as bulk_item:
            bulk_item.append(identifier)

    def instance_create_attr_defs_changed(self, instance_id: str) -> None:
        """Instance attribute definitions changed.

        Triggered by instance 'CreatorAttributeValues' on instance.

        Args:
            instance_id (str): Instance id.

        """
        if self._is_instance_events_ready(instance_id):
            with self.bulk_create_attr_defs_change() as bulk_item:
                bulk_item.append(instance_id)

    def instance_publish_attr_defs_changed(
        self, instance_id: str | None, plugin_name: str
    ) -> None:
        """Instance attribute definitions changed.

        Triggered by instance 'PublishAttributeValues' on instance.

        Args:
            instance_id (str | None): Instance id or None for context.
            plugin_name (str): Plugin name which attribute definitions were
                changed.

        """
        if self._is_instance_events_ready(instance_id):
            with self.bulk_publish_attr_defs_change() as bulk_item:
                bulk_item.append((instance_id, plugin_name))

    def instance_values_changed(
        self, instance_id: str | None, new_values: dict[str, Any]
    ) -> None:
        """Instance value changed.

        Triggered by `CreatedInstance, 'CreatorAttributeValues'
            or 'PublishAttributeValues' on instance.

        Args:
            instance_id (str | None): Instance id or None for context.
            new_values (dict[str, Any]): Changed values.

        """
        if self._is_instance_events_ready(instance_id):
            with self.bulk_value_changes() as bulk_item:
                bulk_item.append((instance_id, new_values))

    def instance_requirement_changed(self, instance_id: str) -> None:
        """Instance requirement changed.

        Triggered by `CreatedInstance`.

        Args:
            instance_id (str | None): Instance id.

        """
        if self._is_instance_events_ready(instance_id):
            with self.bulk_instance_requirement_change() as bulk_item:
                bulk_item.append(instance_id)

    def instance_parent_changed(self, instance_id: str) -> None:
        """Instance parent changed.

        Triggered by `CreatedInstance`.

        Args:
            instance_id (str | None): Instance id.

        """
        if self._is_instance_events_ready(instance_id):
            with self.bulk_instance_parent_change() as bulk_item:
                bulk_item.append(instance_id)

    # --- context change callbacks ---
    def publish_attribute_value_changed(
        self, plugin_name: str, value: dict[str, Any] | None
    ) -> None:
        """Context publish attribute values changed.

        Triggered by instance 'PublishAttributeValues' on context.

        Args:
            plugin_name (str): Plugin name which changed value.
            value (dict[str, Any] | None): Changed values.

        """
        self.instance_values_changed(
            None,
            {
                "publish_attributes": {
                    plugin_name: value,
                },
            },
        )

    def reset_instances(self) -> None:
        """Reload instances"""
        self._instances_by_id = collections.OrderedDict()

        # Collect instances
        error_message = "Collection of instances for creator {} failed. {}"
        failed_info = []
        for creator in self.sorted_creators:
            label = creator.label
            identifier = creator.identifier
            failed = False
            add_traceback = False
            exc_info = None
            try:
                creator.collect_instances()

            except CreatorError:
                failed = True
                exc_info = sys.exc_info()
                self.log.warning(error_message.format(identifier, exc_info[1]))

            except:  # noqa: E722
                failed = True
                add_traceback = True
                exc_info = sys.exc_info()
                self.log.warning(
                    error_message.format(identifier, ""),
                    exc_info=True
                )

            if failed:
                failed_info.append(
                    prepare_failed_creator_operation_info(
                        identifier, label, exc_info, add_traceback
                    )
                )

        if failed_info:
            raise CreatorsCollectionFailed(failed_info)

    def find_convertor_items(self) -> None:
        """Go through convertor plugins to look for items to convert.

        Raises:
            ConvertorsFindFailed: When one or more convertors fails during
                finding.

        """
        self.convertor_items_by_id = {}

        failed_info = []
        for convertor in self.convertors_plugins.values():
            try:
                convertor.find_instances()

            except:  # noqa: E722
                failed_info.append(
                    prepare_failed_convertor_operation_info(
                        convertor.identifier, sys.exc_info()
                    )
                )
                self.log.warning(
                    (
                        "Failed to find instances of"
                        f" convertor \"{convertor.identifier}\""
                    ),
                    exc_info=True
                )

        if failed_info:
            raise ConvertorsFindFailed(failed_info)

    def execute_autocreators(self) -> None:
        """Execute discovered AutoCreator plugins.

        Reset instances if any autocreator executed properly.

        """
        failed_info = []
        for creator in self.sorted_autocreators:
            identifier = creator.identifier
            _, fail_info = self._create_with_unified_error(identifier, creator)
            if fail_info is not None:
                failed_info.append(fail_info)

        if failed_info:
            raise CreatorsCreateFailed(failed_info)

    def get_folder_entities(
        self, folder_paths: Iterable[str]
    ) -> dict[str, dict[str, Any] | None]:
        """Get folder entities by paths.

        Args:
            folder_paths (Iterable[str]): Folder paths.

        Returns:
            dict[str, dict[str, Any] | None]: Folder entities by path.

        """
        output = {
            folder_path: None
            for folder_path in folder_paths
        }
        remainder_paths = set()
        for folder_path in output:
            # Skip invalid folder paths (folder name or empty path)
            if not folder_path or "/" not in folder_path:
                continue

            if folder_path not in self._folder_entities_by_path:
                remainder_paths.add(folder_path)
                continue

            output[folder_path] = self._folder_entities_by_path[folder_path]

        if not remainder_paths:
            return output

        found_paths = set()
        for folder_entity in ayon_api.get_folders(
            self.project_name,
            folder_paths=remainder_paths,
        ):
            folder_path = folder_entity["path"]
            found_paths.add(folder_path)
            output[folder_path] = folder_entity
            self._folder_entities_by_path[folder_path] = folder_entity

        # Cache empty folder entities
        for path in remainder_paths - found_paths:
            self._folder_entities_by_path[path] = None

        return output

    def get_task_entities(
        self,
        task_names_by_folder_paths: dict[str, set[str]]
    ) -> dict[str, dict[str, dict[str, Any] | None]]:
        """Get task entities by folder path and task name.

        Entities are cached until reset.

        Args:
            task_names_by_folder_paths (dict[str, set[str]]): Task names by
                folder path.

        Returns:
            dict[str, dict[str, dict[str, Any]]]: Task entities by folder path
                and task name.

        """
        output = {}
        for folder_path, task_names in task_names_by_folder_paths.items():
            if folder_path is None:
                continue
            output[folder_path] = {
                task_name: None
                for task_name in task_names
                if task_name is not None
            }

        missing_folder_paths = set()
        for folder_path, output_task_entities_by_name in output.items():
            if not output_task_entities_by_name:
                continue

            if folder_path not in self._task_ids_by_folder_path:
                missing_folder_paths.add(folder_path)
                continue

            all_tasks_filled = True
            task_ids = self._task_ids_by_folder_path[folder_path]
            task_entities_by_name = {}
            for task_id in task_ids:
                task_entity = self._task_entities_by_id.get(task_id)
                if task_entity is None:
                    all_tasks_filled = False
                    continue
                task_entities_by_name[task_entity["name"]] = task_entity

            any_missing = False
            for task_name in set(output_task_entities_by_name):
                task_entity = task_entities_by_name.get(task_name)
                if task_entity is None:
                    any_missing = True
                    continue

                output_task_entities_by_name[task_name] = task_entity

            if any_missing and not all_tasks_filled:
                missing_folder_paths.add(folder_path)

        if not missing_folder_paths:
            return output

        folder_entities_by_path = self.get_folder_entities(
            missing_folder_paths
        )
        folder_path_by_id = {}
        for folder_path, folder_entity in folder_entities_by_path.items():
            if folder_entity is not None:
                folder_path_by_id[folder_entity["id"]] = folder_path

        if not folder_path_by_id:
            return output

        # Prefill with empty lists to also cache folders without tasks
        task_entities_by_parent_id = {
            folder_id: []
            for folder_id in folder_path_by_id
        }
        for task_entity in ayon_api.get_tasks(
            self.project_name,
            folder_ids=folder_path_by_id.keys()
        ):
            folder_id = task_entity["folderId"]
            task_entities_by_parent_id[folder_id].append(task_entity)

        for folder_id, task_entities in task_entities_by_parent_id.items():
            folder_path = folder_path_by_id[folder_id]
            task_ids = set()
            task_names = set()
            for task_entity in task_entities:
                task_id = task_entity["id"]
                task_name = task_entity["name"]
                task_ids.add(task_id)
                task_names.add(task_name)
                self._task_entities_by_id[task_id] = task_entity

                output[folder_path][task_name] = task_entity
            self._task_ids_by_folder_path[folder_path] = task_ids
            self._task_names_by_folder_path[folder_path] = task_names

        return output

    def get_folder_entity(
        self,
        folder_path: str | None,
    ) -> dict[str, Any] | None:
        """Get folder entity by path.

        Entities are cached until reset.

        Args:
            folder_path (str | None): Folder path.

        Returns:
            dict[str, Any] | None: Folder entity.

        """
        if not folder_path:
            return None
        return self.get_folder_entities([folder_path]).get(folder_path)

    def get_task_entity(
        self,
        folder_path: str | None,
        task_name: str | None,
    ) -> dict[str, Any] | None:
        """Get task entity by name and folder path.

        Entities are cached until reset.

        Args:
            folder_path (str | None): Folder path.
            task_name (str | None): Task name.

        Returns:
            dict[str, Any] | None: Task entity.

        """
        if not folder_path or not task_name:
            return None

        output = self.get_task_entities({folder_path: {task_name}})
        return output.get(folder_path, {}).get(task_name)

    def get_instances_folder_entities(
        self, instances: Iterable[CreatedInstance] | None = None
    ) -> dict[str, dict[str, Any] | None]:
        if instances is None:
            instances = self._instances_by_id.values()
        instances = list(instances)
        output = {
            instance.id: None
            for instance in instances
        }
        if not instances:
            return output

        folder_paths = {
            instance.get("folderPath")
            for instance in instances
        }
        folder_paths.discard(None)
        folder_entities_by_path = self.get_folder_entities(folder_paths)
        for instance in instances:
            folder_path = instance.get("folderPath")
            output[instance.id] = folder_entities_by_path.get(folder_path)
        return output

    def get_instances_task_entities(
        self, instances: Iterable[CreatedInstance] | None = None
    ) -> dict[str, dict[str, Any] | None]:
        """Get task entities for instances.

        Args:
            instances (Iterable[CreatedInstance] | None): Instances to
                get task entities. If not provided all instances are used.

        Returns:
            dict[str, dict[str, Any] | None]: Task entity by instance id.

        """
        if instances is None:
            instances = self._instances_by_id.values()
        instances = list(instances)

        output = {
            instance.id: None
            for instance in instances
        }
        if not instances:
            return output

        filtered_instances = []
        task_names_by_folder_path = collections.defaultdict(set)
        for instance in instances:
            folder_path = instance.get("folderPath")
            task_name = instance.get("task")
            if not folder_path or not task_name:
                continue
            filtered_instances.append(instance)
            task_names_by_folder_path[folder_path].add(task_name)

        task_entities_by_folder_path = self.get_task_entities(
            task_names_by_folder_path
        )
        for instance in filtered_instances:
            folder_path = instance["folderPath"]
            task_name = instance["task"]
            output[instance.id] = (
                task_entities_by_folder_path[folder_path][task_name]
            )

        return output

    def get_instances_context_info(
        self, instances: Iterable[CreatedInstance] | None = None
    ) -> dict[str, InstanceContextInfo]:
        """Validate 'folder' and 'task' instance context.

        Args:
            instances (Iterable[CreatedInstance] | None): Instances to
                validate. If not provided all instances are validated.

        Returns:
            dict[str, InstanceContextInfo]: Validation results by instance id.

        """
        # Use all instances from context if 'instances' are not passed
        if instances is None:
            instances = self._instances_by_id.values()
        instances = tuple(instances)
        info_by_instance_id = {
            instance.id: InstanceContextInfo(
                instance.get("folderPath"),
                instance.get("task"),
                False,
                False,
            )
            for instance in instances
        }

        # Skip if instances are empty
        if not info_by_instance_id:
            return info_by_instance_id

        project_name = self.project_name

        to_validate = []
        task_names_by_folder_path = collections.defaultdict(set)
        for instance in instances:
            context_info = info_by_instance_id[instance.id]
            if instance.has_promised_context:
                context_info.folder_is_valid = True
                context_info.task_is_valid = True
                # NOTE missing task type
                continue
            # TODO allow context promise
            folder_path = context_info.folder_path
            if not folder_path:
                continue

            if folder_path in self._folder_entities_by_path:
                folder_entity = self._folder_entities_by_path[folder_path]
                if folder_entity is None:
                    continue
                context_info.folder_is_valid = True

            task_name = context_info.task_name
            if task_name is not None:
                tasks_cache = self._task_names_by_folder_path.get(folder_path)
                if tasks_cache is not None:
                    context_info.task_is_valid = task_name in tasks_cache
                    continue

            to_validate.append(instance)
            task_names_by_folder_path[folder_path].add(task_name)

        if not to_validate:
            return info_by_instance_id

        # Backwards compatibility for cases where folder name is set instead
        #   of folder path
        folder_paths = set()
        task_names_by_folder_name = {}
        task_names_by_folder_path_clean = {}
        for folder_path, task_names in task_names_by_folder_path.items():
            if folder_path is None:
                continue

            clean_task_names = {
                task_name
                for task_name in task_names
                if task_name
            }

            if "/" not in folder_path:
                task_names_by_folder_name[folder_path] = clean_task_names
                continue

            folder_paths.add(folder_path)
            if not clean_task_names:
                continue

            task_names_by_folder_path_clean[folder_path] = clean_task_names

        folder_paths_by_name = collections.defaultdict(list)
        if task_names_by_folder_name:
            for folder_entity in ayon_api.get_folders(
                project_name,
                folder_names=task_names_by_folder_name.keys(),
                fields={"name", "path"}
            ):
                folder_name = folder_entity["name"]
                folder_path = folder_entity["path"]
                folder_paths_by_name[folder_name].append(folder_path)

        folder_path_by_name = {}
        for folder_name, paths in folder_paths_by_name.items():
            if len(paths) != 1:
                continue
            path = paths[0]
            folder_path_by_name[folder_name] = path
            folder_paths.add(path)
            clean_task_names = task_names_by_folder_name[folder_name]
            if not clean_task_names:
                continue
            folder_task_names = task_names_by_folder_path_clean.setdefault(
                path, set()
            )
            folder_task_names |= clean_task_names

        folder_entities_by_path = self.get_folder_entities(folder_paths)
        task_entities_by_folder_path = self.get_task_entities(
            task_names_by_folder_path_clean
        )

        for instance in to_validate:
            folder_path = instance["folderPath"]
            task_name = instance.get("task")
            if folder_path and "/" not in folder_path:
                new_folder_path = folder_path_by_name.get(folder_path)
                if new_folder_path:
                    folder_path = new_folder_path
                    instance["folderPath"] = new_folder_path

            folder_entity = folder_entities_by_path.get(folder_path)
            if not folder_entity:
                continue
            context_info = info_by_instance_id[instance.id]
            context_info.folder_is_valid = True

            # Output of 'get_task_entities' contains requested task names
            #   with 'None' value if task was not found
            if (
                not task_name
                or task_entities_by_folder_path.get(
                    folder_path, {}
                ).get(task_name) is not None
            ):
                context_info.task_is_valid = True
        return info_by_instance_id

    def save_changes(self) -> None:
        """Save changes. Update all changed values."""
        if not self.host_is_valid:
            missing_methods = self.get_host_misssing_methods(self.host)
            raise HostMissRequiredMethod(self.host, missing_methods)

        self._save_context_changes()
        self._save_instance_changes()

    def _save_context_changes(self) -> None:
        """Save global context values."""
        changes = self.context_data_changes()
        if changes:
            data = self.context_data_to_store()
            self.host.update_context_data(data, changes)
            self._original_context_data = copy.deepcopy(
                self.context_data_to_store()
            )

    def _save_instance_changes(self) -> None:
        """Save instance specific values."""
        instances_by_identifier = collections.defaultdict(list)
        for instance in self._instances_by_id.values():
            instance_changes = instance.changes()
            if not instance_changes:
                continue

            identifier = instance.creator_identifier
            instances_by_identifier[identifier].append(
                UpdateData(instance, instance_changes)
            )

        if not instances_by_identifier:
            return

        error_message = "Instances update of creator \"{}\" failed. {}"
        failed_info = []

        for creator in self.get_sorted_creators(
            instances_by_identifier.keys()
        ):
            identifier = creator.identifier
            update_list = instances_by_identifier[identifier]
            if not update_list:
                continue

            label = creator.label
            failed = False
            add_traceback = False
            exc_info = None
            try:
                creator.update_instances(update_list)

            except CreatorError:
                failed = True
                exc_info = sys.exc_info()
                self.log.warning(
                    error_message.format(identifier, exc_info[1])
                )

            except:  # noqa: E722
                failed = True
                add_traceback = True
                exc_info = sys.exc_info()
                self.log.warning(
                    error_message.format(identifier, ""), exc_info=True)

            if failed:
                failed_info.append(
                    prepare_failed_creator_operation_info(
                        identifier, label, exc_info, add_traceback
                    )
                )
            else:
                for update_data in update_list:
                    instance = update_data.instance
                    instance.mark_as_stored()

        if failed_info:
            raise CreatorsSaveFailed(failed_info)

    def remove_instances(
        self,
        instances: list[CreatedInstance],
        sender: str | None = None,
    ) -> None:
        """Remove instances from context.

        All instances that don't have creator identifier leading to existing
            creator are just removed from context.

        Args:
            instances (list[CreatedInstance]): Instances that should be
                removed. Remove logic is done using creator, which may require
                to do other cleanup than just remove instance from context.
            sender (str | None): Sender of the event.

        """
        instance_ids_by_parent_id = collections.defaultdict(set)
        for instance in self.instances:
            instance_ids_by_parent_id[instance.parent_instance_id].add(
                instance.id
            )

        instances_to_remove = list(instances)
        ids_to_remove = {
            instance.id
            for instance in instances_to_remove
        }
        _queue = collections.deque()
        _queue.extend(instances_to_remove)
        # Add children with parent lifetime flag
        while _queue:
            instance = _queue.popleft()
            ids_to_remove.add(instance.id)
            children_ids = instance_ids_by_parent_id[instance.id]
            for children_id in children_ids:
                if children_id in ids_to_remove:
                    continue
                instance = self._instances_by_id[children_id]
                if instance.parent_flags & ParentFlags.parent_lifetime:
                    instances_to_remove.append(instance)
                    ids_to_remove.add(instance.id)
                    _queue.append(instance)

        instances_by_identifier = collections.defaultdict(list)
        for instance in instances_to_remove:
            identifier = instance.creator_identifier
            instances_by_identifier[identifier].append(instance)

        # Just remove instances from context if creator is not available
        missing_creators = set(instances_by_identifier) - set(self.creators)
        miss_creator_instances = []
        for identifier in missing_creators:
            miss_creator_instances.extend(instances_by_identifier[identifier])

        with self.bulk_remove_instances(sender):
            self._remove_instances(miss_creator_instances, sender)

            error_message = "Instances removement of creator \"{}\" failed. {}"
            failed_info = []
            # Remove instances by creator plugin order
            for creator in self.get_sorted_creators(
                instances_by_identifier.keys()
            ):
                identifier = creator.identifier
                # Filter instances by current state of 'CreateContext'
                # - in case instances were already removed as subroutine of
                #   previous create plugin.
                creator_instances = [
                    instance
                    for instance in instances_by_identifier[identifier]
                    if instance.id in self._instances_by_id
                ]
                if not creator_instances:
                    continue

                label = creator.label
                failed = False
                add_traceback = False
                exc_info = None
                try:
                    creator.remove_instances(creator_instances)

                except CreatorError:
                    failed = True
                    exc_info = sys.exc_info()
                    self.log.warning(
                        error_message.format(identifier, exc_info[1])
                    )

                except (KeyboardInterrupt, SystemExit):
                    raise

                except:  # noqa: E722
                    failed = True
                    add_traceback = True
                    exc_info = sys.exc_info()
                    self.log.warning(
                        error_message.format(identifier, ""),
                        exc_info=True
                    )

                if failed:
                    failed_info.append(
                        prepare_failed_creator_operation_info(
                            identifier, label, exc_info, add_traceback
                        )
                    )

        if failed_info:
            raise CreatorsRemoveFailed(failed_info)

    @property
    def collection_shared_data(self) -> dict[str, Any]:
        """Access to shared data that can be used during creator's collection.

        Returns:
            dict[str, Any]: Shared data.

        Raises:
            UnavailableSharedData: When called out of collection phase.
        """

        if self._collection_shared_data is None:
            raise UnavailableSharedData(
                "Accessed Collection shared data out of collection phase"
            )
        return self._collection_shared_data

    def run_convertor(self, convertor_identifier: str) -> None:
        """Run convertor plugin by identifier.

        Conversion is skipped if convertor is not available.

        Args:
            convertor_identifier (str): Identifier of convertor.
        """

        convertor = self.convertors_plugins.get(convertor_identifier)
        if convertor is not None:
            convertor.convert()

    def run_convertors(self, convertor_identifiers: Iterable[str]) -> None:
        """Run convertor plugins by identifiers.

        Conversion is skipped if convertor is not available. It is recommended
        to trigger reset after conversion to reload instances.

        Args:
            convertor_identifiers (Iterable[str]): Identifiers of convertors
                to run.

        Raises:
            ConvertorsConversionFailed: When one or more convertors fails.
        """

        failed_info = []
        for convertor_identifier in convertor_identifiers:
            try:
                self.run_convertor(convertor_identifier)

            except:  # noqa: E722
                failed_info.append(
                    prepare_failed_convertor_operation_info(
                        convertor_identifier, sys.exc_info()
                    )
                )
                self.log.warning(
                    (
                        "Failed to convert instances of"
                        f" convertor \"{convertor_identifier}\""
                    ),
                    exc_info=True
                )

        if failed_info:
            raise ConvertorsConversionFailed(failed_info)

    def _register_event_callback(
        self, topic: str, callback: Callable
    ) -> EventCallback:
        return self._event_hub.add_callback(topic, callback)

    def _emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None = None,
        sender: str | None = None,
    ) -> "Event":
        if data is None:
            data = {}
        data.setdefault("create_context", self)
        return self._event_hub.emit(topic, data, sender)

    def _remove_instances(
        self,
        instances: Iterable[CreatedInstance],
        sender: str | None = None,
    ) -> None:
        with self.bulk_remove_instances(sender) as bulk_info:
            for instance in instances:
                obj = self._instances_by_id.pop(instance.id, None)
                if obj is not None:
                    bulk_info.append(obj)

    def _create_with_unified_error(
        self,
        identifier: str,
        creator: BaseCreator | None,
        *args: Any,
        **kwargs: Any
    ) -> tuple[Any | None, dict[str, Any] | None]:
        error_message = "Failed to run Creator with identifier \"{}\". {}"

        label = None
        add_traceback = False
        result = None
        fail_info = None
        exc_info = None
        success = False

        try:
            # Try to get creator and his label
            if creator is None:
                creator = self._get_creator_in_create(identifier)
            label = getattr(creator, "label", label)

            # Run create
            with self.bulk_add_instances():
                result = creator.create(*args, **kwargs)
            success = True

        except CreatorError:
            exc_info = sys.exc_info()
            self.log.warning(error_message.format(identifier, exc_info[1]))

        except:  # noqa: E722
            add_traceback = True
            exc_info = sys.exc_info()
            self.log.warning(
                error_message.format(identifier, ""),
                exc_info=True
            )

        if not success:
            fail_info = prepare_failed_creator_operation_info(
                identifier, label, exc_info, add_traceback
            )
        return result, fail_info

    def _is_instance_events_ready(self, instance_id: str | None) -> bool:
        # Context is ready
        if instance_id is None:
            return True
        # Instance is not in yet in context
        if instance_id not in self._instances_by_id:
            return False

        # Instance in 'collect' bulk will be ignored
        for instance in self._bulk_info["add"].get_data():
            if instance.id == instance_id:
                return False
        return True

    @contextmanager
    def _bulk_context(
        self, key: str, sender: str | None
    ) -> Generator[BulkInfo, None, None]:
        bulk_info = self._bulk_info[key]
        bulk_info.set_sender(sender)

        bulk_info.increase()
        if key not in self._bulk_order:
            self._bulk_order.append(key)
        try:
            yield bulk_info
        finally:
            bulk_info.decrease()
            if bulk_info:
                self._bulk_finished(key)

    def _bulk_finished(self, key: str) -> None:
        if self._bulk_order[0] != key:
            return

        self._bulk_order.pop(0)
        self._bulk_finish(key)

        while self._bulk_order:
            key = self._bulk_order[0]
            if not self._bulk_info[key]:
                break
            self._bulk_order.pop(0)
            self._bulk_finish(key)

    def _bulk_finish(self, key: str) -> None:
        bulk_info = self._bulk_info[key]
        sender = bulk_info.get_sender()
        data = bulk_info.pop_data()
        if key == "add":
            self._bulk_add_instances_finished(data, sender)
        elif key == "remove":
            self._bulk_remove_instances_finished(data, sender)
        elif key == "change":
            self._bulk_values_change_finished(data, sender)
        elif key == "pre_create_attrs_change":
            self._bulk_pre_create_attrs_change_finished(data, sender)
        elif key == "create_attrs_change":
            self._bulk_create_attrs_change_finished(data, sender)
        elif key == "publish_attrs_change":
            self._bulk_publish_attrs_change_finished(data, sender)
        elif key == "requirement_change":
            self._bulk_instance_requirement_change_finished(data, sender)
        elif key == "parent_change":
            self._bulk_instance_parent_change_finished(data, sender)

    def _bulk_add_instances_finished(
        self,
        instances_to_validate: list[CreatedInstance],
        sender: str | None
    ) -> None:
        if not instances_to_validate:
            return

        # Cache folder and task entities for all instances at once, so
        #   plugins asking for them per instance don't query them one by one
        self.get_instances_context_info(instances_to_validate)

        # Signature check is slow, run it only once per plugin
        new_style_convert_by_plugin = {
            plugin: is_func_signature_supported(
                plugin.convert_attribute_values, self, None
            )
            for plugin in self.plugins_with_defs
        }

        # Set publish attributes before bulk callbacks are triggered
        for instance in instances_to_validate:
            publish_attributes = instance.publish_attributes
            # Prepare publish plugin attributes and set it on instance
            for plugin in self.plugins_with_defs:
                try:
                    if new_style_convert_by_plugin[plugin]:
                        plugin.convert_attribute_values(self, instance)

                    elif plugin.__instanceEnabled__:
                        output = plugin.convert_attribute_values(
                            publish_attributes
                        )
                        if output:
                            publish_attributes.update(output)

                except Exception:
                    self.log.error(
                        "Failed to convert attribute values of"
                        f" plugin '{plugin.__name__}'",
                        exc_info=True
                    )

            for plugin in self.plugins_with_defs:
                attr_defs: list[AbstractAttrDef] | None = None
                try:
                    attr_defs = plugin.get_attr_defs_for_instance(
                        self, instance
                    )
                except Exception:
                    self.log.error(
                        "Failed to get attribute definitions"
                        f" from plugin '{plugin.__name__}'.",
                        exc_info=True
                    )

                if not attr_defs:
                    continue
                instance.set_publish_plugin_attr_defs(
                    plugin.__name__, attr_defs
                )

        self._emit_event(
            INSTANCE_ADDED_TOPIC,
            {
                "instances": instances_to_validate,
            },
            sender,
        )

    def _bulk_remove_instances_finished(
        self,
        instances_to_remove: list[CreatedInstance],
        sender: str | None
    ) -> None:
        if not instances_to_remove:
            return

        self._emit_event(
            INSTANCE_REMOVED_TOPIC,
            {
                "instances": instances_to_remove,
            },
            sender,
        )

    def _bulk_values_change_finished(
        self,
        changes: list[tuple[str | None, dict[str, Any]]],
        sender: str | None,
    ) -> None:
        if not changes:
            return
        item_data_by_id = {}
        for item_id, item_changes in changes:
            item_values = item_data_by_id.setdefault(item_id, {})
            if "creator_attributes" in item_changes:
                current_value = item_values.setdefault(
                    "creator_attributes", {}
                )
                current_value.update(
                    item_changes.pop("creator_attributes")
                )

            if "publish_attributes" in item_changes:
                current_publish = item_values.setdefault(
                    "publish_attributes", {}
                )
                for plugin_name, plugin_value in item_changes.pop(
                    "publish_attributes"
                ).items():
                    if plugin_value is None:
                        current_publish[plugin_name] = None
                        continue
                    plugin_changes = current_publish.setdefault(
                        plugin_name, {}
                    )
                    if plugin_changes is None:
                        current_publish[plugin_name] = plugin_value
                    else:
                        plugin_changes.update(plugin_value)

            item_values.update(item_changes)

        event_changes = []
        for item_id, item_changes in item_data_by_id.items():
            instance = self.get_instance_by_id(item_id)
            event_changes.append({
                "instance": instance,
                "changes": item_changes,
            })

        event_data = {
            "changes": event_changes,
        }

        self._emit_event(
            VALUE_CHANGED_TOPIC,
            event_data,
            sender
        )

    def _bulk_pre_create_attrs_change_finished(
        self, identifiers: list[str], sender: str | None
    ) -> None:
        if not identifiers:
            return
        identifiers = list(set(identifiers))
        self._emit_event(
            PRE_CREATE_ATTR_DEFS_CHANGED_TOPIC,
            {
                "identifiers": identifiers,
            },
            sender,
        )

    def _bulk_create_attrs_change_finished(
        self, instance_ids: list[str], sender: str | None
    ) -> None:
        if not instance_ids:
            return

        instances = [
            self.get_instance_by_id(instance_id)
            for instance_id in set(instance_ids)
        ]
        self._emit_event(
            CREATE_ATTR_DEFS_CHANGED_TOPIC,
            {
                "instances": instances,
            },
            sender,
        )

    def _bulk_publish_attrs_change_finished(
        self,
        attr_info: list[tuple[str, str | None]],
        sender: str | None,
    ) -> None:
        if not attr_info:
            return

        instance_changes = {}
        for instance_id, plugin_name in attr_info:
            instance_data = instance_changes.setdefault(
                instance_id,
                {
                    "instance": None,
                    "plugin_names": set(),
                }
            )
            instance = self.get_instance_by_id(instance_id)
            instance_data["instance"] = instance
            instance_data["plugin_names"].add(plugin_name)

        self._emit_event(
            PUBLISH_ATTR_DEFS_CHANGED_TOPIC,
            {"instance_changes": instance_changes},
            sender,
        )

    def _bulk_instance_requirement_change_finished(
        self,
        instance_ids: list[str],
        sender: str | None,
    ) -> None:
        if not instance_ids:
            return

        instances = [
            self.get_instance_by_id(instance_id)
            for instance_id in set(instance_ids)
        ]

        self._emit_event(
            INSTANCE_REQUIREMENT_CHANGED_TOPIC,
            {"instances": instances},
            sender,
        )

    def _bulk_instance_parent_change_finished(
        self,
        instance_ids: list[str],
        sender: str | None,
    ) -> None:
        if not instance_ids:
            return

        instances = [
            self.get_instance_by_id(instance_id)
            for instance_id in set(instance_ids)
        ]

        self._emit_event(
            INSTANCE_PARENT_CHANGED_TOPIC,
            {"instances": instances},
            sender,
        )
