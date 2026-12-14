from __future__ import annotations

import copy
import typing
from typing import Any

from ayon_core.lib import Logger
from ayon_core.settings import get_project_settings
from ayon_core.pipeline.plugin_discover import discover_with_report

from .plugins import (
    LoadPlugin,
    LoaderPlugin,
    ProductLoaderPlugin,
    LoaderHookPlugin,
    add_hooks_to_loader,
    LegacyLoadPlugin,
)
from .structures import RepresentationContext, ContainerItem

if typing.TYPE_CHECKING:
    import logging

    from ayon_core.host import AbstractHost


class LoadContext:
    """Context of logic related to loading.

    To be able to load anything in a DCC using AYON is to have load plugins.
    Load plugin is responsible for loading representation. To maintain the
    loaded content it is usually necessary to store some metadata in workfile.

    Loaded content is refered to as a 'container' which is a helper wrapper
    to manage loaded the content, to be able to switch versions or switch to
    different representation (png -> exr), or to remove them from the scene.
    """
    def __init__(self, host: AbstractHost) -> None:
        self.log: logging.Logger = Logger.get_logger(self.__class__.__name__)
        self._host: AbstractHost = host
        self._shared_data: dict[str, Any] = {}
        self._plugins: dict[str, LoadPlugin] = {}
        self._plugins_discovered: bool = False
        self._project_settings: dict[str, Any] | None = None
        # Containers are collected on first access. Loading does not need
        #   them and listing them can be slow in big scenes.
        self._containers: dict[str, ContainerItem] | None = None

    @property
    def host(self) -> AbstractHost:
        return self._host

    def reset(self) -> None:
        """Reset plugins, settings and containers.

        Everything is collected again on next access.
        """
        self._plugins = {}
        self._plugins_discovered = False
        self._project_settings = None
        self.reset_containers()

    def reset_containers(self) -> None:
        """Forget collected containers.

        Containers are collected again on next access.
        """
        self._shared_data = {}
        self._containers = None

    def get_project_name(self) -> str:
        return self.host.get_current_project_name()

    def get_project_settings(self) -> dict[str, Any]:
        if self._project_settings is not None:
            return copy.deepcopy(self._project_settings)

        project_settings = get_project_settings(self.get_project_name())
        self._project_settings = project_settings
        return copy.deepcopy(project_settings)

    def get_plugins(self) -> dict[str, LoadPlugin]:
        if not self._plugins_discovered:
            self._collect_plugins()
        return self._plugins

    def get_plugin(self, identifier: str) -> LoadPlugin | None:
        """Get plugin by identifier.

        Args:
            identifier (str): Plugin identifier.

        Returns:
            LoadPlugin | None: Load plugin or None if not found.

        """
        return self._get_plugin_by_identifier(identifier, validate=False)

    def add_containers(self, containers: list[ContainerItem]) -> None:
        """Called by load plugins.

        Args:
            containers (list[ContainerItem]): Containers to add.

        """
        if self._containers is None:
            # Not collected yet, they will be found on collection.
            return

        for container in containers:
            if container.id in self._containers:
                # self._log.warning()
                continue
            self._containers[container.id] = container

    def get_container_by_id(
        self, scene_identifier: str
    ) -> ContainerItem | None:
        return self.get_containers().get(scene_identifier)

    def get_containers(self) -> dict[str, ContainerItem]:
        if self._containers is None:
            self._collect_containers()
        return self._containers

    @property
    def shared_data(self) -> dict[str, Any]:
        """Access to shared data of load plugins.

        It is common that load plugins do store data the same way for all
        containers. This helps to share data between the plugins.

        Returns:
            dict[str, Any]: Shared data.

        """
        return self._shared_data

    def load_representations(
        self,
        identifier: str,
        representation_contexts: list[RepresentationContext],
    ) -> list[ContainerItem]:
        """Load representations.

        Args:
            identifier (str): Load plugin identifier.
            representation_contexts (list[RepresentationContext]): List of
                representation contexts.

        Returns:
            list[ContainerItem]: List of loaded containers.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        return plugin.load_representations(representation_contexts)

    def change_representations(
        self,
        identifier: str,
        items: list[tuple[ContainerItem, RepresentationContext]],
    ) -> None:
        """Change representations of loaded containers.

        Args:
            identifier (str): Load plugin identifier.
            items (list[tuple[ContainerItem, RepresentationContext]]): List
                of containers and their new representation contexts.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        return plugin.change_representations(items)

    def remove_containers(
        self,
        identifier: str,
        containers: list[ContainerItem],
    ) -> None:
        """Remove containers content with metadata from scene.

        Args:
            identifier (str): Load plugin identifier.
            containers (list[ContainerItem]): Containers to remove.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        return plugin.remove_containers(containers)

    def can_switch_container(
        self,
        identifier: str,
        container: ContainerItem,
    ) -> bool:
        """Check if container can be switched.

        Args:
            identifier: Load plugin identifier.
            container (ContainerItem): Container to check.

        Returns:
            bool: True if container can be switched, False otherwise.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        return plugin.can_switch_container(container)

    def switch_containers(
        self,
        identifier: str,
        containers: list[ContainerItem],
    ) -> list[ContainerItem]:
        """Switch containers of other load plugins.

        Args:
            identifier: Load plugin identifier.
            containers (list[ContainerItem]): Containers to switch.

        Raises:
            UnsupportedSwitchError: If switching is not supported.

        Returns:
            list[ContainerItem]: New containers after switching.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        return plugin.switch_containers(containers)

    def _collect_plugins(self) -> None:
        result = discover_with_report(
            (LoadPlugin, LoaderPlugin, LoaderHookPlugin)
        )
        project_settings = self.get_project_settings()

        plugins_by_id = {}
        for cls in result[LoadPlugin].plugins:
            try:
                plugin = cls(self, project_settings)
            except Exception:
                self.log.warning(
                    f"Failed to initialize plugin {cls.__name__}",
                    exc_info=True
                )
                continue
            plugins_by_id[plugin.identifier] = plugin

        hooks = result[LoaderHookPlugin].plugins
        sorted_hooks = sorted(hooks, key=lambda hook: hook.order)
        for plugin in result[LoaderPlugin].plugins:
            if issubclass(plugin, ProductLoaderPlugin):
                continue
            compatible_hooks = [
                hook_cls
                for hook_cls in sorted_hooks
                if hook_cls.is_compatible(plugin)
            ]
            add_hooks_to_loader(plugin, compatible_hooks)
            try:
                plugin = LegacyLoadPlugin(plugin, self, project_settings)
            except Exception:
                self.log.warning(
                    f"Failed to initialize plugin {plugin.__name__}",
                    exc_info=True
                )
                continue

            plugins_by_id[plugin.identifier] = plugin

        for plugin in plugins_by_id.values():
            plugin.post_initialize()

        self._plugins_discovered = True
        self._plugins = plugins_by_id

    def _get_plugin_by_identifier(
        self, identifier: str, validate: bool,
    ) -> LoadPlugin | None:
        if not self._plugins_discovered:
            self._collect_plugins()
        plugin = self._plugins.get(identifier)
        if validate and plugin is None:
            # QUESTION: Use custom exception?
            raise ValueError(
                f"Plugin with identifier '{identifier}' not found."
            )
        return plugin

    def _collect_containers(self) -> None:
        self._containers = {}
        for plugin in self.get_plugins().values():
            plugin.collect_containers()
