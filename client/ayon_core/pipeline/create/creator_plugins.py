"""Creator plugins for the create process."""
from __future__ import annotations

from abc import ABC, abstractmethod
import collections
import copy
import os
from typing import TYPE_CHECKING, Any, Callable
import warnings

from ayon_core.lib import (
    Logger,
    get_version_from_path,
    is_func_signature_supported,
)
from ayon_core.pipeline.plugin_discover import (
    deregister_plugin,
    deregister_plugin_path,
    discover,
    discover_with_report,
    register_plugin,
    register_plugin_path,
)
from ayon_core.pipeline.staging_dir import (
    StagingDir,
    get_staging_dir_config,
    get_staging_dir_info,
)
from ayon_core.pipeline.version_start import get_versioning_start

from .constants import DEFAULT_VARIANT_VALUE
from .product_name import get_product_name
from .utils import get_last_versions_for_instances
from .structures import CreatedInstance, ProductTypeItem

if TYPE_CHECKING:
    import logging

    from ayon_core.pipeline.plugin_discover import DiscoverResult
    from ayon_core.host import IPublishHost
    from ayon_core.pipeline import Anatomy
    from ayon_core.lib import AbstractAttrDef, IconBase

    from .context import CreateContext, UpdateData


class ProductConvertorPlugin(ABC):
    """Helper for conversion of instances created using legacy creators.

    Conversion from legacy creators would mean to lose legacy instances,
    convert them automatically or write a script which must user run. All of
    these solutions are working but will happen without asking or user must
    know about them. This plugin can be used to show legacy instances in
    Publisher and give user ability to run conversion script.

    Convertor logic should be very simple. Method 'find_instances' is to
    look for legacy instances in scene and possibly call pre-implemented
    'add_convertor_item'.

    User will have ability to trigger conversion which is executed by calling
    'convert' which should call 'remove_convertor_item' when is done.

    It does make sense to add only one or none legacy item to create context
    for convertor as it's not possible to choose which instace are converted
    and which are not.

    Convertor can use 'collection_shared_data' property like creators. Also
    can store any information to it's object for conversion purposes.

    Args:
        create_context (CreateContext): Context which initialized the plugin.
    """

    _log = None

    def __init__(self, create_context: CreateContext) -> None:
        self._create_context = create_context

    @property
    def log(self) -> logging.Logger:
        """Logger of the plugin.

        Returns:
            logging.Logger: Logger with name of the plugin.

        """
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    @property
    def host(self) -> IPublishHost:
        return self._create_context.host

    @property
    @abstractmethod
    def identifier(self) -> str:
        """Converted identifier.

        Returns:
            str: Converted identifier unique for all converters in host.

        """

    @abstractmethod
    def find_instances(self) -> None:
        """Look for legacy instances in the scene.

        Should call 'add_convertor_item' if there is at least one instance to
        convert.

        """

    @abstractmethod
    def convert(self) -> None:
        """Conversion code."""

    @property
    def create_context(self) -> CreateContext:
        """Quick access to create context.

        Returns:
            CreateContext: Context which initialized the plugin.

        """
        return self._create_context

    @property
    def collection_shared_data(self) -> dict[str, Any]:
        """Access to shared data that can be used during 'find_instances'.

        Returns:
            dict[str, Any]: Shared data.

        Raises:
            UnavailableSharedData: When called out of collection phase.

        """
        return self._create_context.collection_shared_data

    def add_convertor_item(self, label: str) -> None:
        """Add item to CreateContext.

        Args:
            label (str): Label of item which will show in UI.

        """
        self._create_context.add_convertor_item(self.identifier, label)

    def remove_convertor_item(self) -> None:
        """Remove legacy item from create context when conversion finished."""
        self._create_context.remove_convertor_item(self.identifier)


class BaseCreator(ABC):
    """Plugin that create and modify instance data before publishing process.

    Single object should be used for multiple instances instead of single
    instance per one creator object. Do not store temp data or mid-process data
    to `self` if it's not Plugin specific.

    Args:
        project_settings (dict[str, Any]): Project settings.
        create_context (CreateContext): Context which initialized creator.
        headless (bool): Running in headless mode.

    """
    # Attribute 'skip_discovery' is used during discovery phase to skip
    #   plugins, which can be used to mark base plugins that should not be
    #   considered as plugins "to use". The discovery logic does NOT use
    #   the attribute value from parent classes. Each base class has to define
    #   the attribute again.
    skip_discovery: bool = True

    # Label shown in UI
    label: str | None = None
    group_label: str | None = None
    # Cached group label after first call 'get_group_label'
    _cached_group_label: str | None = None

    # Order in which will be plugin executed (collect & update instances)
    #   less == earlier -> Order '90' will be processed before '100'
    order: int = 100

    # Variable to store logger
    _log: logging.Logger | None = None

    # Creator is enabled (Probably does not have reason of existence?)
    enabled: bool = True

    # Creator (and product base type) icon
    # - may not be used if `get_icon` is reimplemented
    icon: IconBase | str | None = None

    # Instance attribute definitions that can be changed per instance
    # - returns list of attribute definitions from
    #       `ayon_core.lib.attribute_definitions`
    instance_attr_defs: list[AbstractAttrDef] = []

    # Filtering by host name - can be used to be filtered by host name
    # - used on all hosts when set to 'None' for Backwards compatibility
    #   - was added afterwards
    # QUESTION make this required?
    host_name: str | None = None

    # Settings auto-apply helpers
    # Root key in project settings (mandatory for auto-apply to work)
    settings_category: str | None = None
    # Name of plugin in create settings > class name is used if not set
    settings_name: str | None = None

    product_type_items: list[ProductTypeItem] = []

    def __init__(
        self,
        project_settings: dict[str, Any],
        create_context: CreateContext,
        headless: bool = False
    ) -> None:
        # Reference to CreateContext
        self.create_context: CreateContext = create_context
        self.project_settings = project_settings

        # Creator is running in headless mode (without UI elements)
        # - we may use UI inside processing this attribute should be checked
        self.headless: bool = headless

        self.apply_settings(project_settings)
        self.register_callbacks()

    @staticmethod
    def _get_settings_values(
        project_settings: dict[str, Any],
        category_name: str,
        plugin_name: str
    ) -> dict[str, Any] | None:
        """Helper method to get settings values.

        Args:
            project_settings (dict[str, Any]): Project settings.
            category_name (str): Category of settings.
            plugin_name (str): Name of settings.

        Returns:
            dict[str, Any] | None: Settings values or None.

        """
        settings = project_settings.get(category_name)
        if not settings:
            return None

        create_settings = settings.get("create")
        if not create_settings:
            return None

        return create_settings.get(plugin_name)

    def apply_settings(self, project_settings: dict[str, Any]) -> None:
        """Method called on initialization of plugin to apply settings.

        Default implementation tries to auto-apply settings values if are
            in expected hierarchy.

        Data hierarchy to auto-apply settings:
            ├─ {self.settings_category}                 - Root key in settings
            │ └─ "create"                               - Hardcoded key
            │   └─ {self.settings_name} | {class name}  - Name of plugin
            │     ├─ ... attribute values...            - Attribute/value pair

        It is mandatory to define 'settings_category' attribute. Attribute
        'settings_name' is optional and class name is used if is not defined.

        Example data:
            ProjectSettings {
                "maya": {                    # self.settings_category
                    "create": {              # Hardcoded key
                        "CreateAnimation": { # self.settings_name / class name
                            "enabled": True, # --- Attributes to set ---
                            "optional": True,#
                            "active": True,  #
                            "fps": 25,       # -------------------------
                        },
                        ...
                    },
                    ...
                },
                ...
            }

        Args:
            project_settings (dict[str, Any]): Project settings.
        """

        settings_category = self.settings_category
        if not settings_category:
            return

        cls_name = self.__class__.__name__
        settings_name = self.settings_name or cls_name

        settings = self._get_settings_values(
            project_settings, settings_category, settings_name
        )
        if settings is None:
            self.log.debug(f"No settings found for {cls_name}")
            return

        for key, value in settings.items():
            # Log out attributes that are not defined on plugin object
            # - those may be potential dangerous typos in settings
            if not hasattr(self, key):
                self.log.debug(
                    "Applying settings to unknown attribute '%s' on '%s'.",
                    key, cls_name
                )
            setattr(self, key, value)

        self.product_type_items = self._convert_product_type_items(
            self.product_type_items
        )

    def _convert_product_type_items(
        self, product_type_items: list
    ) -> list[ProductTypeItem]:
        """Helper method to convert product type items from settings."""
        if not product_type_items:
            return []

        first_item = product_type_items[0]
        if isinstance(first_item, ProductTypeItem):
            return product_type_items

        if not isinstance(first_item, dict):
            self.log.warning(
                f"Invalid product type item. Expected 'dict' or"
                f" 'ProductTypeItem', got '{type(first_item)}'."
            )
            return []

        try:
            return [
                ProductTypeItem.from_data(item)
                for item in self.product_type_items
            ]
        except Exception:
            self.log.warning(
                "Failed to convert product type items"
                " to ProductTypeItem instances"
            )
            return []

    def register_callbacks(self) -> None:
        """Register callbacks for creator.

        Default implementation does nothing. It can be overridden to register
        callbacks for creator.
        """

    @property
    def identifier(self) -> str:
        """Identifier of creator (must be unique).

        Default implementation returns plugin's product base type,
        or falls back to product type if product base type is not set.

        """
        return self.product_base_type

    @property
    @abstractmethod
    def product_base_type(self) -> str:
        """Product base type that plugin represents.

        Returns:
            str: Product base type that plugin represents.

        """
        pass

    @property
    def product_type(self) -> str:
        """DEPRECATED use 'product_base_type' instead.

        Kept for backwards compatibility. Warning added 2026/07/16.

        """
        warnings.warn(
            "'product_type' is deprecated, use 'product_base_type' instead.",
            DeprecationWarning,
            stacklevel=2
        )
        return self.product_base_type

    @property
    def project_name(self) -> str:
        """Current project name.

        Returns:
            str: Name of a project.

        """
        return self.create_context.project_name

    @property
    def project_anatomy(self) -> Anatomy:
        """Current project anatomy.

        Returns:
            Anatomy: Project anatomy object.

        """
        return self.create_context.project_anatomy

    @property
    def host(self) -> IPublishHost:
        return self.create_context.host

    def get_group_label(self) -> str:
        """Group label under which are instances grouped in UI.

        Default implementation use attributes in this order:
            - 'group_label' -> 'label' -> 'identifier'

        Keep in mind that 'identifier' uses 'product_base_type' by default.

        Returns:
            str: Group label that can be used for grouping of instances in UI.
                Group label can be overridden by the instance itself.

        """
        if self._cached_group_label is None:
            label = self.identifier
            if self.group_label:
                label = self.group_label
            elif self.label:
                label = self.label
            self._cached_group_label = label
        return self._cached_group_label

    @property
    def log(self) -> logging.Logger:
        """Logger of the plugin.

        Returns:
            logging.Logger: Logger with name of the plugin.

        """
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    def _create_instance(
        self,
        product_name: str,
        data: dict[str, Any],
        product_type: str | None = None,
        product_base_type: str | None = None
    ) -> CreatedInstance:
        """Create instance and add instance to context.

        Args:
            product_name (str): Product name.
            data (dict[str, Any]): Instance data.
            product_type (str | None): Product type, object attribute
                'product_type' is used if not passed.
            product_base_type (str | None): Product base type, object
                attribute 'product_base_type' is used if not passed.

        Returns:
            CreatedInstance: Created instance.

        """
        if not product_base_type:
            product_base_type = self.product_base_type

        if product_type is None:
            product_type = product_base_type

        instance = CreatedInstance(
            product_type=product_type,
            product_name=product_name,
            data=data,
            creator=self,
            product_base_type=product_base_type,
        )
        self._add_instance_to_context(instance)
        return instance

    def _add_instance_to_context(
        self, instance: CreatedInstance
    ) -> None:
        """Helper method to add instance to create context.

        Instances should be stored to DCC workfile metadata to be able reload
        them and also stored to CreateContext in which is creator plugin
        existing at the moment to be able use it without refresh of
        CreateContext.

        Args:
            instance (CreatedInstance): New created instance.

        """
        self.create_context.creator_adds_instance(instance)

    def _remove_instance_from_context(
        self, instance: CreatedInstance
    ) -> None:
        """Helper method to remove instance from create context.

        Instances must be removed from DCC workfile metadat aand from create
        context in which plugin is existing at the moment of removal to
        propagate the change without restarting create context.

        Args:
            instance (CreatedInstance): Instance which should be removed.

        """
        self.create_context.creator_removed_instance(instance)

    @abstractmethod
    def create(self) -> Any:
        """Trigger creation logic usually to create new instance/s."""

    @abstractmethod
    def collect_instances(self) -> None:
        """Collect existing instances related to this creator plugin.

        The implementation differs on host abilities. The creator has to
        collect metadata about instance and create 'CreatedInstance' object
        which should be added to 'CreateContext'.

        Example:
        ```python
        def collect_instances(self):
            # Getting existing instances is different per host implementation
            for instance_data in pipeline.list_instances():
                # Process only instances that were created by this creator
                creator_id = instance_data.get("creator_identifier")
                if creator_id == self.identifier:
                    # Create instance object from existing data
                    instance = CreatedInstance.from_existing(
                        instance_data, self
                    )
                    # Add instance to create context
                    self._add_instance_to_context(instance)
        ```
        """

    @abstractmethod
    def update_instances(
        self, update_list: list[UpdateData]
    ) -> None:
        """Store changes of existing instances so they can be recollected.

        Args:
            update_list (list[UpdateData]): Gets list of tuples. Each item
                contain changed instance and it's changes.
        """

    @abstractmethod
    def remove_instances(
        self, instances: list[CreatedInstance]
    ) -> None:
        """Method called on instance removal.

        Can also remove instance metadata from context but should return
        'True' if did so.

        Args:
            instances (list[CreatedInstance]): Instance objects which should be
                removed.
        """

    def get_icon(self) -> IconBase | str | None:
        """Icon of creator (product base type).

        Can return path to image file or awesome icon name.
        """
        return self.icon

    def get_dynamic_data(
        self,
        project_name: str,
        folder_entity: dict[str, Any] | None,
        task_entity: dict[str, Any] | None,
        variant: str,
        host_name: str,
        instance: CreatedInstance | None = None,
        project_entity: dict[str, Any] | None = None,
        product_type: str | None = None,
    ) -> dict[str, Any]:
        """Dynamic data for product name filling.

        These may be dynamically created based on current context of workfile.

        Default implementation will always return empty dictionary.

        """
        return {}

    def get_product_name(
        self,
        project_name: str,
        folder_entity: dict[str, Any] | None,
        task_entity: dict[str, Any] | None,
        variant: str,
        host_name: str | None = None,
        instance: CreatedInstance | None = None,
        project_entity: dict[str, Any] | None = None,
        product_type: str | None = None,
    ) -> str:
        """Return product name for passed context.

        Method is also called on product name update. In that case origin
        instance is passed in.

        Args:
            project_name (str): Project name.
            folder_entity (dict[str, Any] | None): Folder entity.
            task_entity (dict[str, Any] | None): Task entity.
            variant (str): Product name variant. In most of cases user input.
            host_name (str | None): Which host creates product. Defaults
                to host name on create context.
            instance (CreatedInstance | None): Object of 'CreatedInstance'
                for which is product name updated. Passed only on product name
                update.
            project_entity (dict[str, Any] | None): Project entity.
            product_type (str | None): Product type.

        Returns:
            str: Product name for passed context.

        """
        if host_name is None:
            host_name = self.create_context.host_name

        product_base_type = self.product_base_type
        if product_type is None:
            for product_type_item in self.get_product_type_items():
                product_type = product_type_item.product_type
                break

        if product_type is None:
            product_type = product_base_type

        cur_project_name = self.create_context.get_current_project_name()
        if not project_entity and project_name == cur_project_name:
            project_entity = self.create_context.get_current_project_entity()

        args = (
            project_name,
            folder_entity,
            task_entity,
            variant,
            host_name,
        )
        kwargs = dict(
            instance=instance,
            project_entity=project_entity,
            product_type=product_type,
        )
        # NOTE 'project_entity' and 'product_type' were added at the same time
        #   26/01/19
        if not is_func_signature_supported(
            self.get_dynamic_data, *args, **kwargs
        ):
            kwargs.pop("project_entity")
            kwargs.pop("product_type")

        dynamic_data = self.get_dynamic_data(*args, **kwargs)

        return get_product_name(
            project_name,
            folder_entity=folder_entity,
            task_entity=task_entity,
            product_base_type=product_base_type,
            product_type=product_type,
            host_name=host_name,
            variant=variant,
            dynamic_data=dynamic_data,
            project_settings=self.project_settings,
            project_entity=project_entity,
        )

    def get_instance_attr_defs(self) -> list[AbstractAttrDef]:
        """Plugin attribute definitions.

        Attribute definitions of plugin that hold data about created instance
        and values are stored to metadata for future usage and for publishing
        purposes.

        Note:
            Convert method should be implemented which should care about
            updating keys/values when plugin attributes change.

        Returns:
            list[AbstractAttrDef]: Attribute definitions that can be tweaked
                for created instance.

        """
        return self.instance_attr_defs

    def get_attr_defs_for_instance(
        self, instance: CreatedInstance
    ) -> list[AbstractAttrDef]:
        """Get attribute definitions for an instance.

        Args:
            instance (CreatedInstance): Instance for which to get
                attribute definitions.

        """
        return self.get_instance_attr_defs()

    @property
    def collection_shared_data(self) -> dict[str, Any]:
        """Access to shared data that can be used during creator's collection.

        Returns:
            dict[str, Any]: Shared data.

        Raises:
            UnavailableSharedData: When called out of collection phase.

        """
        return self.create_context.collection_shared_data

    def set_instance_thumbnail_path(
        self,
        instance_id: str,
        thumbnail_path: str | None = None,
    ) -> None:
        """Set path to thumbnail for instance."""

        self.create_context.thumbnail_paths_by_instance_id[instance_id] = (
            thumbnail_path
        )

    def get_next_versions_for_instances(
        self, instances: list[CreatedInstance]
    ) -> dict[str, int | None]:
        """Prepare next versions for instances.

        This is helper method to receive next possible versions for instances.
        It is using context information on instance to receive them,
        'folderPath' and 'product'.

        Output will contain version by each instance id. Products without
        a version get the version start from settings.

        Args:
            instances (list[CreatedInstance]): Instances for which to get next
                versions.

        Returns:
            dict[str, int | None]: Next versions by instance id. Version
                is 'None' if instance has no folder path or product name.
        """
        create_context = self.create_context
        project_name = create_context.project_name
        project_settings = create_context.get_current_project_settings()
        folder_entities_by_path = create_context.get_folder_entities(
            {instance.get("folderPath") for instance in instances}
        )
        last_versions = get_last_versions_for_instances(
            project_name,
            instances,
            use_value_for_missing=True,
            folder_entities=[
                folder_entity
                for folder_entity in folder_entities_by_path.values()
                if folder_entity
            ],
        )
        output: dict[str, int | None] = {}
        for instance in instances:
            last_version = last_versions[instance.id]
            if last_version == -2:
                output[instance.id] = None
                continue

            if last_version >= 0:
                output[instance.id] = last_version + 1
                continue

            task_entity = create_context.get_task_entity(
                instance.get("folderPath"), instance.get("task")
            )
            task_name = task_type = None
            if task_entity:
                task_name = task_entity["name"]
                task_type = task_entity["taskType"]
            output[instance.id] = get_versioning_start(
                project_name,
                create_context.host_name,
                task_name=task_name,
                task_type=task_type,
                product_base_type=instance.product_base_type,
                product_name=instance.product_name,
                project_settings=project_settings,
            )
        return output

    def get_product_type_items(self) -> list[ProductTypeItem]:
        """Get product type the Creator can work with.

        By default, it returns `product_type_items` attribute value that
        can be set by Creator settings. This can be overridden to provide
        different source.

        Product type items are list of ProductTypeItem that
        Creator can create. Label is used in UI to show user-friendly name.
        This dataclass can be easily expanded with data in the future. New
        fields must have default values to not break existing implementations.

        Returns:
            list[ProductTypeItem]: List of product type items.

        """
        return self.product_type_items


class Creator(BaseCreator):
    """Creator that has more information for artist to show in UI.

    Creation requires prepared product name and instance data.
    """
    skip_discovery = True
    # GUI Purposes
    # - default_variants may not be used if `get_default_variants`
    #   is overridden
    default_variants: list[str] = []

    # Default variant used in 'get_default_variant'
    _default_variant: str | None = None

    # Short description of product base type
    # - may not be used if `get_description` is overridden
    description: str | None = None

    # Detailed description of product base type for artists
    # - may not be used if `get_detail_description` is overridden
    detailed_description: str | None = None

    # It does make sense to change context on creation
    # - in some cases it may confuse artists because it would not be used
    #      e.g. for buld creators
    create_allow_context_change: bool = True
    # A thumbnail can be passed in precreate attributes
    # - if is set to True is should expect that a thumbnail path under key
    #   PRE_CREATE_THUMBNAIL_KEY can be sent in data with precreate data
    # - is disabled by default because the feature was added in later stages
    #   and creators who would not expect PRE_CREATE_THUMBNAIL_KEY could
    #   cause issues with instance data
    create_allow_thumbnail: bool = False

    # Precreate attribute definitions showed before creation
    # - similar to instance attribute definitions
    pre_create_attr_defs: list[AbstractAttrDef] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        cls = self.__class__

        # Fix backwards compatibility for plugins which override
        #   'default_variant' attribute directly
        if not isinstance(cls.default_variant, property):
            # Move value from 'default_variant' to '_default_variant'
            cls._default_variant = cls.default_variant
            # Create property 'default_variant' on the class
            cls.default_variant = property(
                cls._get_default_variant_wrap,
                cls._set_default_variant_wrap
            )
        super().__init__(*args, **kwargs)

    @property
    def show_order(self) -> int:
        """Order in which is creator shown in UI.

        Returns:
            int: Order in which is creator shown (less == earlier). By default
                is using Creator's 'order' or processing.
        """
        return self.order

    @abstractmethod
    def create(
        self,
        product_name: str,
        instance_data: dict[str, Any],
        pre_create_data: dict[str, Any],
    ) -> Any:
        """Create new instance and store it.

        Ideally should be stored to workfile using host implementation.

        Args:
            product_name (str): Product name of created instance.
            instance_data (dict[str, Any]): Base data for instance.
            pre_create_data (dict[str, Any]): Data based on pre creation
                attributes. Those may affect how creator works.
        """

    def get_description(self) -> str | None:
        """Short description of product base type and plugin.

        Returns:
            str | None: Short description of product base type.

        """
        return self.description

    def get_detail_description(self) -> str | None:
        """Description of product base type and plugin.

        Can be detailed with markdown or html tags.

        Returns:
            str | None: Detailed description of product base type for
                artist.

        """
        return self.detailed_description

    def get_default_variants(self) -> list[str]:
        """Default variant values for UI tooltips.

        Replacement of `default_variants` attribute. Using method gives
        ability to have some "logic" other than attribute values.

        By default, returns `default_variants` value.

        Returns:
            list[str]: Whisper variants for user input.

        """
        return copy.deepcopy(self.default_variants)

    def get_default_variant(
        self, only_explicit: bool = False
    ) -> str | None:
        """Default variant value that will be used to prefill variant input.

        This is for user input and value may not be content of result from
        `get_default_variants`.

        Note:
            This method does not allow to have empty string as
                default variant.

        Args:
            only_explicit (bool): If True, only explicit default
                variant from '_default_variant' will be returned.

        Returns:
            str | None: Variant value.

        """
        if only_explicit or self._default_variant:
            return self._default_variant

        for variant in self.get_default_variants():
            return variant
        return DEFAULT_VARIANT_VALUE

    def _get_default_variant_wrap(self) -> str:
        """Default variant value that will be used to prefill variant input.

        Wrapper for 'get_default_variant'.

        Notes:
            This method is wrapper for 'get_default_variant'
                for 'default_variant' property, so creator can override
                the method.

        Returns:
            str: Variant value.

        """
        return self.get_default_variant()

    def _set_default_variant_wrap(self, variant: str) -> None:
        """Set default variant value.

        This method is needed for automated settings overrides which are
        changing attributes based on keys in settings.

        Args:
            variant (str): New default variant value.

        """
        self._default_variant = variant

    default_variant: str = property(
        _get_default_variant_wrap,
        _set_default_variant_wrap
    )

    def get_pre_create_attr_defs(self) -> list[AbstractAttrDef]:
        """Plugin attribute definitions needed for creation.
        Attribute definitions of plugin that define how creation will work.
        Values of these definitions are passed to `create` method.

        Note:
            Convert method should be implemented which should care about
            updating keys/values when plugin attributes change.

        Returns:
            list[AbstractAttrDef]: Attribute definitions that can be tweaked
                for created instance.

        """
        return self.pre_create_attr_defs

    def get_staging_dir(
        self, instance: CreatedInstance
    ) -> StagingDir | None:
        """Return the staging dir and persistence from instance.

        Args:
            instance (CreatedInstance): Instance for which should be staging
                dir gathered.

        Returns:
            StagingDir | None: Staging dir path and persistence or None.

        """
        create_ctx = self.create_context
        product_name = instance.get("productName")
        product_base_type = instance.get("productBaseType")
        product_type = instance.get("productType")
        folder_path = instance.get("folderPath")

        if not product_base_type:
            product_base_type = product_type

        # this can only work if product name and folder path are available
        if not product_name or not folder_path:
            return None

        task_entity = create_ctx.get_task_entity(
            folder_path, instance.get("task")
        )
        task_name = task_type = None
        if task_entity:
            task_name = task_entity["name"]
            task_type = task_entity["taskType"]

        anatomy = create_ctx.get_current_project_anatomy()
        project_settings = create_ctx.get_current_project_settings()
        staging_dir_config = get_staging_dir_config(
            create_ctx.project_name,
            task_type,
            task_name,
            product_base_type=product_base_type,
            product_type=product_type,
            product_name=product_name,
            host_name=create_ctx.host_name,
            project_settings=project_settings,
            anatomy=anatomy,
            logger=self.log,
        )
        if not staging_dir_config:
            return None

        template_data = {}
        if "{version" in staging_dir_config["template"]["directory"]:
            template_data["version"] = self._get_staging_dir_version(
                instance
            )

        staging_dir_info = get_staging_dir_info(
            create_ctx.get_current_project_entity(),
            create_ctx.get_folder_entity(folder_path),
            task_entity,
            product_base_type=product_base_type,
            product_type=product_type,
            product_name=product_name,
            host_name=create_ctx.host_name,
            anatomy=anatomy,
            project_settings=project_settings,
            always_return_path=False,
            logger=self.log,
            template_data=template_data,
        )

        return staging_dir_info or None

    def _get_staging_dir_version(self, instance: CreatedInstance) -> int:
        version = instance.get("version")
        if version is not None:
            return version

        create_ctx = self.create_context
        publish_settings = self.project_settings["core"]["publish"]
        follow_workfile_version = (
            publish_settings
            ["CollectAnatomyInstanceData"]
            ["follow_workfile_version"]
        )
        follow_version_hosts = (
            publish_settings
            ["CollectSceneVersion"]
            ["hosts"]
        )

        current_host = create_ctx.host.name
        follow_workfile_version = (
            follow_workfile_version and
            current_host in follow_version_hosts
        )

        # If follow workfile, gather version from workfile path.
        if follow_workfile_version:
            current_workfile = create_ctx.get_current_workfile_path()
            if current_workfile:
                workfile_version = get_version_from_path(current_workfile)
                if workfile_version is not None:
                    return int(workfile_version)

        # Fill-up version with next version available.
        versions = self.get_next_versions_for_instances([instance])
        version, = tuple(versions.values())
        return version

    def apply_staging_dir(
        self, instance: CreatedInstance
    ) -> str | None:
        """Apply staging dir with persistence to instance's transient data.

        Method is called on instance creation and on instance update.

        Args:
            instance (CreatedInstance): Instance for which should be staging
                dir applied.

        Returns:
            str | None: Staging dir path or None if not applied.

        """
        staging_dir_info = self.get_staging_dir(instance)
        if staging_dir_info is None:
            return None

        # path might be already created by get_staging_dir_info
        staging_dir_path = staging_dir_info.directory
        os.makedirs(staging_dir_path, exist_ok=True)

        instance.transient_data.update({
            "stagingDir": staging_dir_path,
            "stagingDir_persistent": staging_dir_info.is_persistent,
            "stagingDir_is_custom": staging_dir_info.is_custom,
        })

        self.log.info(f"Applied staging dir to instance: {staging_dir_path}")

        return staging_dir_path

    def _pre_create_attr_defs_changed(self) -> None:
        """Called when pre-create attribute definitions change.

        Create plugin can call this method when knows that
            'get_pre_create_attr_defs' should be called again.
        """
        self.create_context.create_plugin_pre_create_attr_defs_changed(
            self.identifier
        )


class HiddenCreator(BaseCreator):
    skip_discovery = True

    @abstractmethod
    def create(
        self,
        instance_data: dict[str, Any],
        source_data: dict[str, Any],
    ) -> Any:
        pass


class AutoCreator(BaseCreator):
    """Creator which is automatically triggered without user interaction.

    Can be used e.g. for `workfile`.
    """
    skip_discovery = True

    def remove_instances(self, instances: list[CreatedInstance]) -> None:
        """Skip removal."""


def discover_create_plugins() -> tuple[DiscoverResult, DiscoverResult]:
    """Discover both creator and convertor plugins.

    Creator plugins and convertor plugins are registered using the same paths
        and are discovered together. This function does import the modules
        only once and returns both results.

    Returns:
        tuple[DiscoverResult, DiscoverResult]: Tuple of discovery results for
            creator and convertor plugins.

    """
    result = discover_with_report(
        (BaseCreator, ProductConvertorPlugin),
    )
    return result[BaseCreator], result[ProductConvertorPlugin]


def discover_creator_plugins(
    *args: Any, **kwargs: Any
) -> list[type[BaseCreator]] | DiscoverResult:
    """DEPRECATED Discover creator plugins.

    Use `discover_create_plugins` instead which discovers both creator and
        convertor plugins together.

    Args:
        *args (Any): Positional arguments passed to 'discover'.
        **kwargs (Any): Keyword arguments passed to 'discover'.

    Returns:
        list[type[BaseCreator]] | DiscoverResult: Discovered creator
            plugins, or discovery result if 'return_report' is 'True'.

    """
    return discover(BaseCreator, *args, **kwargs)


def discover_convertor_plugins(
    *args: Any, **kwargs: Any
) -> list[type[ProductConvertorPlugin]] | DiscoverResult:
    """DEPRECATED Discover convertor plugins.

    Use `discover_create_plugins` instead which discovers both creator and
        convertor plugins together.

    Args:
        *args (Any): Positional arguments passed to 'discover'.
        **kwargs (Any): Keyword arguments passed to 'discover'.

    Returns:
        list[type[ProductConvertorPlugin]] | DiscoverResult: Discovered
            convertor plugins, or discovery result if 'return_report'
            is 'True'.

    """
    return discover(ProductConvertorPlugin, *args, **kwargs)


def register_creator_plugin(
    plugin: type[BaseCreator] | type[ProductConvertorPlugin],
) -> None:
    if issubclass(plugin, BaseCreator):
        register_plugin(BaseCreator, plugin)

    elif issubclass(plugin, ProductConvertorPlugin):
        register_plugin(ProductConvertorPlugin, plugin)


def deregister_creator_plugin(
    plugin: type[BaseCreator] | type[ProductConvertorPlugin],
) -> None:
    if issubclass(plugin, BaseCreator):
        deregister_plugin(BaseCreator, plugin)

    elif issubclass(plugin, ProductConvertorPlugin):
        deregister_plugin(ProductConvertorPlugin, plugin)


def register_creator_plugin_path(path: str) -> None:
    register_plugin_path(BaseCreator, path)
    register_plugin_path(ProductConvertorPlugin, path)


def deregister_creator_plugin_path(path: str) -> None:
    deregister_plugin_path(BaseCreator, path)
    deregister_plugin_path(ProductConvertorPlugin, path)


def cache_and_get_instances(
    creator: BaseCreator,
    shared_key: str,
    list_instances_func: Callable[[], list[dict[str, Any]]],
) -> dict[str, list[Any]]:
    """Common approach to cache instances in shared data.

    This is helper function which does not handle cases when a 'shared_key' is
    used for different list instances functions. The same approach of caching
    instances into 'collection_shared_data' is not required but is so common
    we've decided to unify it to some degree.

    Function 'list_instances_func' is called only if 'shared_key' is not
    available in 'collection_shared_data' on creator.

    Args:
        creator (Creator): Plugin which would like to get instance data.
        shared_key (str): Key under which output of function will be stored.
        list_instances_func (Function): Function that will return instance data
            if data were not yet stored under 'shared_key'.

    Returns:
        dict[str, dict[str, Any]]: Cached instances by creator identifier from
            result of passed function.

    """
    if shared_key not in creator.collection_shared_data:
        value = collections.defaultdict(list)
        for instance in list_instances_func():
            identifier = instance.get("creator_identifier")
            value[identifier].append(instance)
        creator.collection_shared_data[shared_key] = value
    return creator.collection_shared_data[shared_key]
