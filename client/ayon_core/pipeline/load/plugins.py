"""Plugins for loading representations and products into host applications."""
from __future__ import annotations

from abc import ABC, abstractmethod
import collections
import contextlib
import logging
import os
import typing
import uuid
from typing import Any, Optional, Type

from ayon_core.lib import Logger
from ayon_core.lib.attribute_definitions import AbstractAttrDef
from ayon_core.pipeline.plugin_discover import (
    deregister_plugin,
    deregister_plugin_path,
    discover,
    register_plugin,
    register_plugin_path,
)
from ayon_core.settings import get_project_settings

from .structures import (
    RepresentationContext,
    ContainerItem,
    LoadItem,
    LoadItemResult,
)
from .utils import LoadError, get_representation_path_from_context

if typing.TYPE_CHECKING:
    from .context import LoadContext


class LoaderPlugin(list):
    """Load representation into host application"""

    # Attribute 'skip_discovery' is used during discovery phase to skip
    #   plugins, which can be used to mark base plugins that should not be
    #   considered as plugins "to use". The discovery logic does NOT use
    #   the attribute value from parent classes. Each base class has to define
    #   the attribute again.
    skip_discovery = True

    product_types: set[str] = set()
    product_base_types: Optional[set[str]] = None
    representations = set()
    extensions = {"*"}
    order = 0
    is_multiple_contexts_compatible = False
    enabled = True

    options = []

    log = Logger.get_logger("ProductLoader")

    @classmethod
    def apply_settings(cls, project_settings):
        host_name = os.environ.get("AYON_HOST_NAME")
        plugin_type = "load"
        plugin_type_settings = (
            project_settings
            .get(host_name, {})
            .get(plugin_type, {})
        )
        global_type_settings = (
            project_settings
            .get("core", {})
            .get(plugin_type, {})
        )
        if not global_type_settings and not plugin_type_settings:
            return

        plugin_name = cls.__name__

        plugin_settings = None
        # Look for plugin settings in host specific settings
        if plugin_name in plugin_type_settings:
            plugin_settings = plugin_type_settings[plugin_name]

        # Look for plugin settings in global settings
        elif plugin_name in global_type_settings:
            plugin_settings = global_type_settings[plugin_name]

        if not plugin_settings:
            return

        print(f">>> We have preset for {plugin_name}")
        for option, value in plugin_settings.items():
            if option == "enabled" and value is False:
                print("  - is disabled by preset")
            else:
                print(f"  - setting `{option}`: `{value}`")
            setattr(cls, option, value)

    @classmethod
    def has_valid_extension(cls, repre_entity):
        """Has representation document valid extension for loader.

        Args:
            repre_entity (dict[str, Any]): Representation entity.

        Returns:
             bool: Representation has valid extension
        """
        if "*" in cls.extensions:
            return True

        # Get representation main file extension from 'context'
        repre_context = repre_entity.get("context") or {}
        ext = repre_context.get("ext")
        if not ext:
            # Legacy way how to get extensions
            path = repre_entity.get("attrib", {}).get("path")
            if not path:
                cls.log.info(
                    "Representation doesn't have known source of extension"
                    " information."
                )
                return False

            cls.log.debug("Using legacy source of extension from path.")
            ext = os.path.splitext(path)[-1].lstrip(".")

        # If representation does not have extension then can't be valid
        if not ext:
            return False

        valid_extensions_low = {ext.lower() for ext in cls.extensions}
        return ext.lower() in valid_extensions_low

    @classmethod
    def is_compatible_loader(cls, context):
        """Return whether a loader is compatible with a context.

        On override make sure it is overridden as class or static method.

        This checks the product type and the representation for the given
        loader plugin.

        Args:
            context (dict[str, Any]): Documents of context for which should
                be loader used.

        Returns:
            bool: Is loader compatible for context.
        """

        plugin_repre_names = cls.get_representations()

        # If the product base type isn't defined on the loader plugin,
        # then we will use the product types.
        plugin_product_filter = cls.product_base_types
        if plugin_product_filter is None:
            plugin_product_filter = cls.product_types

        if plugin_product_filter:
            plugin_product_filter = set(plugin_product_filter)

        repre_entity = context.get("representation")
        product_entity = context["product"]

        # If no representation names, product types or extensions are defined
        # then loader is not compatible with any context.
        if (
            not plugin_repre_names
            or not plugin_product_filter
            or not cls.extensions
        ):
            return False

        # If no representation entity is provided then loader is not
        # compatible with context.
        if not repre_entity:
            return False

        # Check the compatibility with the representation names.
        plugin_repre_names = set(plugin_repre_names)
        if (
            "*" not in plugin_repre_names
            and repre_entity["name"] not in plugin_repre_names
        ):
            return False

        # Check the compatibility with the extension of the representation.
        if not cls.has_valid_extension(repre_entity):
            return False

        product_type = product_entity.get("productType")
        product_base_type = product_entity.get("productBaseType")

        # Use product base type if defined, otherwise use product type.
        product_filter = product_base_type
        # If there is no product base type defined in the product entity,
        # then we will use the product type.
        if product_filter is None:
            product_filter = product_type

        # If wildcard is used in product types or base types,
        # then we will consider the loader compatible with any product type.
        if "*" in plugin_product_filter:
            return True

        # compatibility with legacy loader
        if cls.product_base_types is None and product_base_type:
            cls.log.error(
                f"Loader {cls.__name__} is doesn't specify "
                "`product_base_types` but product entity has "
                f"`productBaseType` defined as `{product_base_type}`. "
            )

        return product_filter in plugin_product_filter

    @classmethod
    def get_representations(cls):
        """Representation names with which is plugin compatible.

        Empty set makes the plugin incompatible with any representation. To
            allow compatibility with all representations use '{"*"}'.

        Returns:
            set[str]: Names with which is plugin compatible.

        """
        return cls.representations

    @classmethod
    def filepath_from_context(cls, context):
        return get_representation_path_from_context(context)

    def load(self, context, name=None, namespace=None, options=None):
        """Load asset via database

        Arguments:
            context (dict): Full parenthood of representation to load
            name (str, optional): Use pre-defined name
            namespace (str, optional): Use pre-defined namespace
            options (dict, optional): Additional settings dictionary

        """
        raise NotImplementedError("Loader.load() must be "
                                  "implemented by subclass")

    def update(self, container, context):
        """Update `container` to `representation`

        Args:
            container (avalon-core:container-1.0): Container to update,
                from `host.ls()`.
            context (dict): Update the container to this representation.

        """
        raise NotImplementedError("Loader.update() must be "
                                  "implemented by subclass")

    def remove(self, container):
        """Remove a container

        Arguments:
            container (avalon-core:container-1.0): Container to remove,
                from `host.ls()`.

        Returns:
            bool: Whether the container was deleted

        """
        raise NotImplementedError("Loader.remove() must be "
                                  "implemented by subclass")

    @classmethod
    def get_options(cls, contexts):
        """Returns static (cls) options or could collect from 'contexts'.

        Args:
            contexts (list): of repre or product contexts
        Returns:
            (list)
        """
        return cls.options or []

    @classmethod
    def get_representation_name_aliases(cls, representation_name: str):
        """Return representation names to which switching is allowed from
        the input representation name, like an alias replacement of the input
        `representation_name`.

        For example, to allow an automated switch on update from representation
        `ma` to `mb` or `abc`, then when `representation_name` is `ma` return:
            ["mb", "abc"]

        The order of the names in the returned representation names is
        important, because the first one existing under the new version will
        be chosen.

        Returns:
            List[str]: Representation names switching to is allowed on update
              if the input representation name is not found on the new version.
        """
        return []

    def __repr__(self):
        # Avoid printing as a list (due to inheritance), but print like object.
        return object.__repr__(self)


class ProductLoaderPlugin(LoaderPlugin):
    """DEPRECATED was used for product actions. Do not use."""


class LoaderHookPlugin:
    """Plugin that runs before and post specific Loader in 'loaders'

    Should be used as non-invasive method to enrich core loading process.
    Any studio might want to modify loaded data before or after
    they are loaded without need to override existing core plugins.

    The post methods are called after the loader's methods and receive the
    return value of the loader's method as `result` argument.
    """
    order = 0

    @classmethod
    @abstractmethod
    def is_compatible(cls, Loader: Type[LoaderPlugin]) -> bool:
        pass

    @abstractmethod
    def pre_load(
        self,
        plugin: LoaderPlugin,
        context: dict,
        name: Optional[str],
        namespace: Optional[str],
        options: Optional[dict],
    ):
        pass

    @abstractmethod
    def post_load(
        self,
        plugin: LoaderPlugin,
        result: Any,
        context: dict,
        name: Optional[str],
        namespace: Optional[str],
        options: Optional[dict],
    ):
        pass

    @abstractmethod
    def pre_update(
        self,
        plugin: LoaderPlugin,
        container: dict,  # (ayon:container-3.0)
        context: dict,
    ):
        pass

    @abstractmethod
    def post_update(
        self,
        plugin: LoaderPlugin,
        result: Any,
        container: dict,  # (ayon:container-3.0)
        context: dict,
    ):
        pass

    @abstractmethod
    def pre_remove(
        self,
        plugin: LoaderPlugin,
        container: dict,  # (ayon:container-3.0)
    ):
        pass

    @abstractmethod
    def post_remove(
        self,
        plugin: LoaderPlugin,
        result: Any,
        container: dict,  # (ayon:container-3.0)
    ):
        pass


def discover_loader_plugins(project_name=None):
    from ayon_core.lib import Logger
    from ayon_core.pipeline import get_current_project_name

    log = Logger.get_logger("LoaderDiscover")
    if not project_name:
        project_name = get_current_project_name()
    project_settings = get_project_settings(project_name)
    plugins = discover(LoaderPlugin, allow_duplicates=False)
    hooks = discover(LoaderHookPlugin)
    sorted_hooks = sorted(hooks, key=lambda hook: hook.order)
    for plugin in plugins:
        try:
            plugin.apply_settings(project_settings)
        except Exception:
            log.warning(
                f"Failed to apply settings to loader {plugin.__name__}",
                exc_info=True
            )
        compatible_hooks = []
        for hook_cls in sorted_hooks:
            if hook_cls.is_compatible(plugin):
                compatible_hooks.append(hook_cls)
        add_hooks_to_loader(plugin, compatible_hooks)
    return plugins


def add_hooks_to_loader(
    loader_class: LoaderPlugin, compatible_hooks: list[Type[LoaderHookPlugin]]
) -> None:
    """Monkey patch method replacing Loader.load|update|remove methods

    It wraps applicable loaders with pre/post hooks. Discovery is called only
    once per loaders discovery.
    """
    loader_class._load_hooks = compatible_hooks

    def wrap_method(method_name: str):
        original_method = getattr(loader_class, method_name)
        # Method wrapped by previous discovery or inherited from a wrapped
        #   parent class
        original_method = getattr(
            original_method, "_ayon_original_method", original_method
        )

        def wrapped_method(self, *args, **kwargs):
            # Call pre_<method_name> on all hooks
            pre_hook_name = f"pre_{method_name}"

            hooks: list[LoaderHookPlugin] = []
            for cls in loader_class._load_hooks:
                hook = cls()  # Instantiate the hook
                hooks.append(hook)
                pre_hook = getattr(hook, pre_hook_name, None)
                if callable(pre_hook):
                    pre_hook(self, *args, **kwargs)
            # Call original method
            result = original_method(self, *args, **kwargs)
            # Call post_<method_name> on all hooks
            post_hook_name = f"post_{method_name}"
            for hook in hooks:
                post_hook = getattr(hook, post_hook_name, None)
                if callable(post_hook):
                    post_hook(self, result, *args, **kwargs)

            return result

        wrapped_method._ayon_original_method = original_method
        setattr(loader_class, method_name, wrapped_method)

    for method in ("load", "update", "remove"):
        if hasattr(loader_class, method):
            wrap_method(method)


class LoadPlugin(ABC):
    """Base class for load plugins.

    A load plugin loads representations into a host and manages what it
        loaded, called containers.

    Implement 'load', 'update' and 'remove' for a single item. Override
        'load_batch', 'update_batch' or 'remove_batch' instead when the
        whole selection matters, e.g. to place clips on one timeline track
        or to load everything in one undo chunk.

    'LoadContext' calls only the batch methods. Their default
        implementation calls the single item method for each item and
        captures errors per item, so one failing item does not stop the
        others.

    Plugin instances live as long as their 'LoadContext'. Keep state of
        a call in local variables, not on the plugin, and data shared
        during one operation in 'LoadContext.operation_shared_data'.

    Hosts register plugin directories with 'register_load_plugin_path',
        which finds load plugins and legacy loaders.
        'register_loader_plugin_path' finds legacy loaders only.

    Discovery skips classes that set 'skip_discovery = True' in their own
        class body, it is not inherited. Set it on intermediate base
        classes, e.g. a host's base plugin.

    Attributes:
        label (str | None): Label shown in UI. Class name is used if not set.
        order (int): Order in UI.
        icon (dict[str, Any] | None): Icon definition.
        enabled (bool): Disabled plugins are not offered in the loader, but
            still manage their containers.
        product_base_types (set[str]): Compatible product base types,
            '*' for any.
        representations (set[str]): Compatible representation names,
            '*' for any.
        extensions (set[str]): Compatible file extensions, '*' for any.
        settings_category (str | None): Settings category (addon name) used
            to auto-apply settings.
        settings_name (str | None): Key under 'load' used to
            auto-apply settings.

    """
    label: str | None = None
    order: int = 0
    icon: dict[str, Any] | None = None
    enabled: bool = True
    product_base_types: set[str] = set()
    representations: set[str] = set()
    extensions: set[str] = {"*"}

    settings_category: str | None = None
    settings_name: str | None = None
    skip_discovery: bool = True

    def __init__(
        self,
        load_context: LoadContext,
        project_settings: dict[str, Any],
    ) -> None:
        self.log: logging.Logger = Logger.get_logger(self.__class__.__name__)
        self._load_context = load_context
        self.apply_settings(project_settings)
        self.initialize()

    @property
    def identifier(self) -> str:
        """Plugin identifier, stored with containers in the scene.

        Keep it stable, containers of an unknown identifier can't be
            managed.
        """
        return self.__class__.__name__

    @property
    def load_context(self) -> LoadContext:
        return self._load_context

    def initialize(self) -> None:
        """Load plugin custom initialization."""
        pass

    def post_initialize(self) -> None:
        """Called when all plugins are discovered and initialized."""
        pass

    @contextlib.contextmanager
    def operation_scope(self, operation: str):
        """Scope around the plugin's calls during one load operation.

        'LoadContext' enters it when it first calls the plugin during an
            operation and leaves it when the operation finishes, e.g. to
            make the operation one undo step or to pause viewport updates.
            Plugins with the same implementation, e.g. from a host's base
            plugin, share one scope: a switch between them or a layout
            that loads its elements is one step. Plugins that can't be
            undone keep this default, which does nothing.

        Args:
            operation (str): "load", "update", "remove" or "switch" of the
                outermost operation, e.g. to name the undo step.

        """
        yield

    def apply_settings(self, project_settings: dict[str, Any]) -> None:
        """Apply project settings to the plugin.

        Args:
            project_settings (dict[str, Any]): Project settings.

        """
        cls_name = self.__class__.__name__
        settings_name = self.settings_name or cls_name

        settings = project_settings
        for key in (
            self.settings_category,
            "load",
            settings_name,
        ):
            settings = settings.get(key)
            if settings is None:
                self.log.debug(f"No settings found for {cls_name}")
                return

        for key, value in settings.items():
            # Log out attributes that are not defined on plugin object
            # - those may be potential dangerous typos in settings
            if not hasattr(self, key):
                self.log.debug(
                    "Applying settings to unknown attribute"
                    f" '{key}' on '{cls_name}'."
                )
            setattr(self, key, value)

    @abstractmethod
    def collect_containers(self) -> list[ContainerItem]:
        """Containers of this plugin in the current scene.

        The plugin decides how it finds its containers and what identifies
            them. 'scene_identifier' must be unique in the scene and stay
            the same between collections. Keep live scene objects, e.g. the
            node, in 'transient_data'.

        Plugins of one host usually find their containers the same way.
            Implement it once in the host's base plugin and keep the scene
            scan in 'load_context.collection_shared_data', so the scene is
            scanned once for all plugins.

        Returns:
            list[ContainerItem]: Containers of the plugin.

        """
        pass

    def is_representation_compatible(
        self,
        representation_context: RepresentationContext,
    ) -> bool:
        """Check if representation is compatible with the plugin.

        Default implementation uses 'product_base_types', 'representations'
            and 'extensions'.

        Args:
            representation_context (RepresentationContext): Representation
                context.

        Returns:
            bool: True if compatible, False otherwise.

        """
        if (
            not self.product_base_types
            or not self.representations
            or not self.extensions
        ):
            return False

        if (
            "*" not in self.product_base_types
            and representation_context.product_base_type
            not in self.product_base_types
        ):
            return False

        if (
            "*" not in self.representations
            and representation_context.representation_name
            not in self.representations
        ):
            return False

        if "*" in self.extensions:
            return True
        ext = _get_representation_extension(
            representation_context.representation_entity
        )
        return ext in self.extensions

    def get_options(
        self, contexts: list[RepresentationContext]
    ) -> list[AbstractAttrDef]:
        """Option definitions shown to the user before load.

        Values are passed to 'load' in 'LoadItem.options'.

        Args:
            contexts (list[RepresentationContext]): Representations to load.

        Returns:
            list[AbstractAttrDef]: Attribute definitions.

        """
        return []

    def get_default_options(
        self, contexts: list[RepresentationContext]
    ) -> dict[str, Any]:
        """Default values of the options from 'get_options'.

        'LoadContext' fills missing option values with these before load.

        Args:
            contexts (list[RepresentationContext]): Representations to load.

        Returns:
            dict[str, Any]: Default value by option key.

        """
        return {
            attr_def.key: attr_def.default
            for attr_def in self.get_options(contexts)
            if attr_def.is_value_def
        }

    def get_representation_name_aliases(
        self, representation_name: str
    ) -> list[str]:
        """Representation names to update to when the name is missing.

        Used when updating a container to a version that does not have
            a representation with the same name.
        """
        return []

    def filepath_from_context(self, context: RepresentationContext) -> str:
        return get_representation_path_from_context(context.to_legacy_dict())

    def load(self, item: LoadItem) -> list[ContainerItem]:
        """Load one representation.

        Args:
            item (LoadItem): Representation to load with options.

        Returns:
            list[ContainerItem]: Created containers.

        """
        raise NotImplementedError(
            f"'{self.identifier}' does not implement 'load'"
        )

    def update(
        self,
        container: ContainerItem,
        context: RepresentationContext,
    ) -> list[ContainerItem] | None:
        """Update one container to another representation.

        Used to change the version, the representation or the product.

        Args:
            container (ContainerItem): Container to update.
            context (RepresentationContext): Representation to update to.

        The container stays cached in the 'LoadContext' after an update
            in place, so set values the plugin reads later, e.g. a node
            name, on it with 'container[key] = value'.

        Returns:
            list[ContainerItem] | None: Containers after the update, when
                the update replaced or removed 'container', e.g. renamed
                its node or merged it into another container. None when
                'container' was updated in place.

        """
        raise NotImplementedError(
            f"'{self.identifier}' does not implement 'update'"
        )

    def remove(self, container: ContainerItem) -> None:
        """Remove one container with its content from the scene.

        Args:
            container (ContainerItem): Container to remove.

        """
        raise NotImplementedError(
            f"'{self.identifier}' does not implement 'remove'"
        )

    def load_batch(self, items: list[LoadItem]) -> list[LoadItemResult]:
        """Load representations.

        Args:
            items (list[LoadItem]): Representations to load with options.

        Returns:
            list[LoadItemResult]: Result per item, in order of items.

        """
        results = []
        for item in items:
            try:
                containers = self.load(item)
                results.append(LoadItemResult(item, list(containers or [])))
            except Exception as exc:
                self.log.warning("Load failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
        return results

    def update_batch(
        self,
        items: list[tuple[ContainerItem, RepresentationContext]],
    ) -> list[LoadItemResult]:
        """Update containers to other representations.

        Args:
            items (list[tuple[ContainerItem, RepresentationContext]]):
                Containers with the representation to update to.

        Returns:
            list[LoadItemResult]: Result per item, in order of items.

        """
        results = []
        for item in items:
            container, context = item
            try:
                containers = self.update(container, context)
                if containers is None:
                    containers = [container]
                results.append(LoadItemResult(item, containers))
            except Exception as exc:
                self.log.warning("Update failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
        return results

    def remove_batch(
        self, containers: list[ContainerItem]
    ) -> list[LoadItemResult]:
        """Remove containers.

        Args:
            containers (list[ContainerItem]): Containers to remove.

        Returns:
            list[LoadItemResult]: Result per container, in order of
                containers.

        """
        results = []
        for container in containers:
            try:
                self.remove(container)
                results.append(LoadItemResult(container))
            except Exception as exc:
                self.log.warning("Remove failed", exc_info=True)
                results.append(LoadItemResult.from_exception(container, exc))
        return results

    def can_switch_container(self, container: ContainerItem) -> bool:
        """Whether the plugin can take over a container of another plugin.

        Compatibility with the target representation is checked
            separately with 'is_representation_compatible'.

        Args:
            container (ContainerItem): Container of another plugin.

        Returns:
            bool: True if the container can be switched to this plugin.

        """
        return True

    def switch(
        self,
        container: ContainerItem,
        context: RepresentationContext,
    ) -> list[ContainerItem]:
        """Take over a container of another plugin.

        Called by 'switch_batch' for containers of other plugins, the
            plugin's own containers are updated. By default 'context' is
            loaded with 'LoadItem.replaces' set to the old container, then
            the old container is removed through its own plugin, so a
            failed load keeps it. Override to convert the old container
            instead, e.g. to keep edits made in the scene, and call
            'super().switch' for the default.

        Args:
            container (ContainerItem): Container of another plugin.
            context (RepresentationContext): Representation to switch to.

        Returns:
            list[ContainerItem]: Containers replacing the old one, or the
                old container when it was converted in place.

        """
        load_result = self.load_batch([LoadItem(
            context,
            options=self.get_default_options([context]),
            parent_id=container.parent_scene_identifier,
            replaces=container,
        )])[0]
        if not load_result.success:
            raise LoadError(load_result.error)
        containers = load_result.containers
        result = self.load_context.remove_containers([container])
        if not result.success:
            raise LoadError(
                "Loaded the new representation but failed to remove the"
                f" old container: {result.errors[0].error}"
            )
        return containers

    def switch_batch(
        self,
        items: list[tuple[ContainerItem, RepresentationContext]],
    ) -> list[LoadItemResult]:
        """Switch containers to other representations with this plugin.

        The plugin's own containers are updated in one 'update_batch',
            containers of other plugins are taken over with 'switch'.

        Args:
            items (list[tuple[ContainerItem, RepresentationContext]]):
                Containers with the representation to switch to.

        Returns:
            list[LoadItemResult]: Result per item, in order of items.

        """
        results: list[LoadItemResult | None] = [None] * len(items)
        own_indexes = [
            index
            for index, (container, _) in enumerate(items)
            if container.load_plugin_identifier == self.identifier
        ]
        if own_indexes:
            update_results = self.update_batch(
                [items[index] for index in own_indexes]
            )
            for index, result in zip(own_indexes, update_results):
                results[index] = result

        for index, item in enumerate(items):
            if results[index] is not None:
                continue
            container, context = item
            try:
                containers = self.switch(container, context)
                results[index] = LoadItemResult(item, list(containers or []))
            except Exception as exc:
                self.log.warning("Switch failed", exc_info=True)
                results[index] = LoadItemResult.from_exception(item, exc)
        return results


class LegacyLoadPlugin(LoadPlugin):
    """Wraps a 'LoaderPlugin' class so 'LoadContext' can use it.

    A new loader instance is created per call, as before. Legacy loaders
        don't report their containers, the return value of their 'load'
        is available as 'LoadItemResult.legacy_result'.

    Containers are listed with 'host.get_containers()', once for all
        legacy loaders. Each container keeps its record as
        'transient_data["host_record"]', legacy loaders get that record
        unchanged.
    """
    def __init__(
        self,
        plugin_cls: Type[LoaderPlugin],
        load_context: LoadContext,
        project_settings: dict[str, Any],
    ) -> None:
        self._plugin_cls = plugin_cls
        self.label = getattr(plugin_cls, "label", None) or plugin_cls.__name__
        self.order = plugin_cls.order
        icon = getattr(plugin_cls, "icon", None)
        if isinstance(icon, str):
            icon = {
                "type": "awesome-font",
                "name": icon,
                "color": getattr(plugin_cls, "color", None) or "white",
            }
        self.icon = icon
        super().__init__(load_context, project_settings)

    @property
    def identifier(self) -> str:
        return self._plugin_cls.__name__

    @property
    def plugin_cls(self) -> Type[LoaderPlugin]:
        return self._plugin_cls

    def apply_settings(self, project_settings: dict[str, Any]) -> None:
        try:
            self._plugin_cls.apply_settings(project_settings)
        except Exception:
            name = self._plugin_cls.__name__
            self.log.warning(f"Failed to apply settings for plugin: {name}")
        # Settings may disable the loader
        self.enabled = self._plugin_cls.enabled

    def is_representation_compatible(
        self,
        representation_context: RepresentationContext,
    ) -> bool:
        legacy_context = representation_context.to_legacy_dict()
        return self._plugin_cls.is_compatible_loader(legacy_context)

    def get_options(
        self, contexts: list[RepresentationContext]
    ) -> list[AbstractAttrDef]:
        return self._plugin_cls.get_options(
            [context.to_legacy_dict() for context in contexts]
        )

    def get_representation_name_aliases(
        self, representation_name: str
    ) -> list[str]:
        return self._plugin_cls.get_representation_name_aliases(
            representation_name
        )

    def collect_containers(self) -> list[ContainerItem]:
        shared_data = self.load_context.collection_shared_data
        records_by_loader = shared_data.get("legacy_host_records")
        if records_by_loader is None:
            records_by_loader = self._list_host_records()
            shared_data["legacy_host_records"] = records_by_loader

        containers = []
        for record in records_by_loader.get(self.identifier, []):
            container = self._container_from_host_record(record)
            if container is not None:
                containers.append(container)
        return containers

    def load(self, item: LoadItem) -> list[ContainerItem]:
        self._load_legacy(item)
        return []

    def load_batch(self, items: list[LoadItem]) -> list[LoadItemResult]:
        results = []
        for item in items:
            try:
                legacy_result = self._load_legacy(item)
                results.append(
                    LoadItemResult(item, legacy_result=legacy_result)
                )
            except Exception as exc:
                self.log.warning("Load failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
        return results

    def update(
        self,
        container: ContainerItem,
        context: RepresentationContext,
    ) -> None:
        record = self._get_host_record(container)
        self._plugin_cls().update(record, context.to_legacy_dict())
        self._sync_host_record(record, context)

    def remove(self, container: ContainerItem) -> None:
        self._plugin_cls().remove(self._get_host_record(container))

    def can_switch_container(self, container: ContainerItem) -> bool:
        # Legacy loaders take over containers only with their 'switch'
        return (
            hasattr(self._plugin_cls, "switch")
            and not getattr(self._plugin_cls, "is_utility", False)
        )

    def switch(
        self,
        container: ContainerItem,
        context: RepresentationContext,
    ) -> list[ContainerItem]:
        if not hasattr(self._plugin_cls, "switch"):
            return super().switch(container, context)
        record = self._get_host_record(container)
        self._plugin_cls().switch(record, context.to_legacy_dict())
        self._sync_host_record(record, context)
        return [container]

    def switch_batch(
        self,
        items: list[tuple[ContainerItem, RepresentationContext]],
    ) -> list[LoadItemResult]:
        if not hasattr(self._plugin_cls, "switch"):
            return super().switch_batch(items)

        # A legacy 'switch' gets all containers, also its own, as before
        results = []
        for item in items:
            try:
                results.append(LoadItemResult(item, self.switch(*item)))
            except Exception as exc:
                self.log.warning("Switch failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
        return results

    def _list_host_records(self) -> dict[str, list[dict[str, Any]]]:
        """Records of 'host.get_containers()' by loader identifier."""
        records_by_loader = collections.defaultdict(list)
        get_containers = getattr(
            self.load_context.host, "get_containers", None
        )
        if get_containers is None:
            return records_by_loader
        try:
            for record in get_containers():
                records_by_loader[record.get("loader")].append(record)
        except Exception:
            self.log.error(
                "Failed to get containers from host", exc_info=True
            )
        return records_by_loader

    def _container_from_host_record(
        self, record: dict[str, Any]
    ) -> ContainerItem | None:
        object_name = record.get("objectName")
        repre_id = record.get("representation")
        try:
            uuid.UUID(repre_id)
        except (ValueError, TypeError, AttributeError):
            self.log.warning(
                f"Container '{object_name}' is skipped, its representation"
                f" id '{repre_id}' is not valid."
            )
            return None

        if not object_name:
            object_name = uuid.uuid4().hex
            self.log.warning(
                f"Container of '{self.identifier}' has no 'objectName',"
                " it gets a new identifier on each listing."
            )

        return ContainerItem(
            load_plugin_identifier=self.identifier,
            scene_identifier=object_name,
            project_name=(
                record.get("project_name")
                or self.load_context.get_project_name()
            ),
            representation_id=repre_id,
            label=record.get("name"),
            namespace=record.get("namespace"),
            version_locked=bool(record.get("version_locked")),
            transient_data={"host_record": record},
        )

    def _get_host_record(self, container: ContainerItem) -> dict[str, Any]:
        record = container.transient_data.get("host_record")
        if record is None:
            raise LoadError(
                f"Container '{container.label}' has no host record, legacy"
                f" loader '{self.identifier}' can't use it."
            )
        return record

    @staticmethod
    def _sync_host_record(
        record: dict[str, Any], context: RepresentationContext
    ) -> None:
        record["representation"] = context.representation_id
        if "project_name" in record:
            record["project_name"] = context.project_name

    def _load_legacy(self, item: LoadItem) -> Any:
        context = item.context
        return self._plugin_cls().load(
            context.to_legacy_dict(),
            context.product_name,
            None,
            dict(item.options),
        )


def _get_representation_extension(repre_entity: dict[str, Any]) -> str:
    """Main file extension of a representation, without the dot."""
    ext = (repre_entity.get("context") or {}).get("ext")
    if not ext:
        path = repre_entity.get("attrib", {}).get("path") or ""
        ext = os.path.splitext(path)[-1]
    return ext.lstrip(".").lower()


def register_loader_plugin(plugin):
    return register_plugin(LoaderPlugin, plugin)


def deregister_loader_plugin(plugin):
    deregister_plugin(LoaderPlugin, plugin)


def deregister_loader_plugin_path(path):
    deregister_plugin_path(LoaderPlugin, path)


def register_loader_plugin_path(path):
    return register_plugin_path(LoaderPlugin, path)


def register_loader_hook_plugin(plugin):
    return register_plugin(LoaderHookPlugin, plugin)


def deregister_loader_hook_plugin(plugin):
    deregister_plugin(LoaderHookPlugin, plugin)


def register_loader_hook_plugin_path(path):
    return register_plugin_path(LoaderHookPlugin, path)


def deregister_loader_hook_plugin_path(path):
    deregister_plugin_path(LoaderHookPlugin, path)


def register_load_plugin_path(path: str) -> None:
    """Register a directory with load plugins and legacy loaders."""
    register_plugin_path(LoadPlugin, path)
    register_plugin_path(LoaderPlugin, path)


def deregister_load_plugin_path(path: str) -> None:
    """Deregister load plugin path."""
    deregister_plugin_path(LoadPlugin, path)
    deregister_plugin_path(LoaderPlugin, path)
