from __future__ import annotations

import collections
import copy
import typing
from typing import Any, Callable, Iterable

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
from .structures import (
    RepresentationContext,
    ContainerItem,
    LoadItem,
    LoadItemResult,
    LoadResult,
    container_from_host_record,
)
from .exceptions import UnavailableSharedData
from .utils import get_representation_contexts_by_ids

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
        self._collection_shared_data: dict[str, Any] | None = None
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
                self.log.warning(
                    f"Container '{container.id}' is already collected."
                )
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
    def collection_shared_data(self) -> dict[str, Any]:
        """Data shared between load plugins while collecting containers.

        Plugins that list their containers themselves can keep a scene scan
            here, so other plugins reuse it instead of scanning again.
            The data are cleared when the collection finishes, so they
            can't get stale.

        Raises:
            UnavailableSharedData: When used outside of collection.

        Returns:
            dict[str, Any]: Shared data.

        """
        if self._collection_shared_data is None:
            raise UnavailableSharedData(
                "Shared data are available only during container collection."
            )
        return self._collection_shared_data

    def get_representation_contexts(
        self,
        representation_ids: Iterable[str],
        project_name: str | None = None,
    ) -> dict[str, RepresentationContext]:
        """Representation contexts by representation id.

        All entities are queried in a few requests, not per representation.

        Args:
            representation_ids (Iterable[str]): Representation ids.
            project_name (str | None): Project name. Current project is
                used if not passed.

        Returns:
            dict[str, RepresentationContext]: Contexts by representation
                id. Representations that were not found are missing.

        """
        if project_name is None:
            project_name = self.get_project_name()
        legacy_contexts = get_representation_contexts_by_ids(
            project_name, set(representation_ids)
        )
        return {
            repre_id: RepresentationContext.from_legacy_dict(context)
            for repre_id, context in legacy_contexts.items()
            if context["representation"] is not None
        }

    def load_representations(
        self,
        identifier: str,
        items: Iterable[LoadItem | RepresentationContext | str],
        options: dict[str, Any] | None = None,
    ) -> LoadResult:
        """Load representations with a load plugin.

        Loading is not idempotent, loading the same representation twice
            creates two containers.

        Args:
            identifier (str): Load plugin identifier.
            items (Iterable[LoadItem | RepresentationContext | str]):
                What to load. Representation ids are loaded from the
                current project.
            options (dict[str, Any] | None): Option values used for items
                that are not 'LoadItem'.

        Returns:
            LoadResult: Result per item, in order of items.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        items = list(items)
        repre_ids = [item for item in items if isinstance(item, str)]
        contexts_by_id = {}
        if repre_ids:
            contexts_by_id = self.get_representation_contexts(repre_ids)

        load_items = []
        results = []
        for item in items:
            if isinstance(item, str):
                context = contexts_by_id.get(item)
                if context is None:
                    results.append(LoadItemResult(
                        item, error=f"Representation '{item}' not found"
                    ))
                    continue
                item = context

            if isinstance(item, RepresentationContext):
                item = LoadItem(item, options=dict(options or {}))

            if not plugin.is_representation_compatible(item.context):
                results.append(LoadItemResult(
                    item,
                    error=(
                        f"'{identifier}' can't load"
                        f" '{item.context.representation_name}'"
                        f" of '{item.context.product_name}'"
                    ),
                ))
                continue
            load_items.append(item)
            results.append(None)

        batch_results = self._call_batch(
            plugin, plugin.load_batch, load_items
        )
        batch_results.reverse()
        results = [
            batch_results.pop() if result is None else result
            for result in results
        ]
        result = LoadResult(results)
        self.add_containers(result.containers)
        return result

    def change_representations(
        self,
        items: Iterable[tuple[ContainerItem, RepresentationContext]],
    ) -> LoadResult:
        """Update containers to other representations.

        Each container is updated by the plugin that loaded it.

        Args:
            items (Iterable[tuple[ContainerItem, RepresentationContext]]):
                Containers with the representation to update to.

        Returns:
            LoadResult: Result per item, in order of items.

        """
        def _update_batch(plugin, plugin_items):
            batch_results = plugin.update_batch(plugin_items)
            for batch_result in batch_results:
                if batch_result.success:
                    container, context = batch_result.item
                    container.set_representation(
                        context.project_name, context.representation_id
                    )
            return batch_results

        return self._run_per_plugin(
            list(items), lambda item: item[0], _update_batch
        )

    def remove_containers(
        self,
        containers: Iterable[ContainerItem],
    ) -> LoadResult:
        """Remove containers with their content from the scene.

        Each container is removed by the plugin that loaded it.

        Args:
            containers (Iterable[ContainerItem]): Containers to remove.

        Returns:
            LoadResult: Result per container, in order of containers.

        """
        result = self._run_per_plugin(
            list(containers),
            lambda container: container,
            lambda plugin, plugin_items: plugin.remove_batch(plugin_items),
        )
        if self._containers is not None:
            for item_result in result.items:
                if item_result.success:
                    self._containers.pop(item_result.item.id, None)
        return result

    def _run_per_plugin(
        self,
        items: list[Any],
        get_container: Callable[[Any], ContainerItem],
        run_batch: Callable[[LoadPlugin, list[Any]], list[LoadItemResult]],
    ) -> LoadResult:
        """Call a batch method once per plugin that owns the containers."""
        items_by_plugin_id = collections.defaultdict(list)
        for index, item in enumerate(items):
            plugin_id = get_container(item).load_plugin_identifier
            items_by_plugin_id[plugin_id].append((index, item))

        results = [None] * len(items)
        for plugin_id, indexed_items in items_by_plugin_id.items():
            plugin = self.get_plugin(plugin_id)
            if plugin is None:
                for index, item in indexed_items:
                    results[index] = LoadItemResult(
                        item, error=f"Load plugin '{plugin_id}' not found"
                    )
                continue

            plugin_items = [item for _, item in indexed_items]
            batch_results = self._call_batch(
                plugin,
                lambda _items: run_batch(plugin, _items),
                plugin_items,
            )
            for (index, _), batch_result in zip(indexed_items, batch_results):
                results[index] = batch_result
        return LoadResult(results)

    def _call_batch(
        self,
        plugin: LoadPlugin,
        method: Callable[[list[Any]], list[LoadItemResult]],
        items: list[Any],
    ) -> list[LoadItemResult]:
        """Call a plugin batch method and validate its results.

        A batch that raises fails for all its items.
        """
        if not items:
            return []
        try:
            results = list(method(items))
        except Exception as exc:
            self.log.warning(
                f"'{plugin.identifier}' failed", exc_info=True
            )
            return [LoadItemResult.from_exception(item, exc) for item in items]

        if len(results) != len(items):
            message = (
                f"'{plugin.identifier}' returned {len(results)} results"
                f" for {len(items)} items"
            )
            self.log.error(message)
            return [LoadItemResult(item, error=message) for item in items]
        return results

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
        self._collection_shared_data = {}
        try:
            records_by_plugin_id = self._get_host_records_by_plugin_id()
            for plugin_id, plugin in self.get_plugins().items():
                records = records_by_plugin_id.pop(plugin_id, [])
                try:
                    containers = plugin.collect_containers(records)
                except Exception:
                    self.log.warning(
                        f"Failed to collect containers of '{plugin_id}'",
                        exc_info=True,
                    )
                    continue
                self.add_containers(containers or [])

            # Keep containers of unknown or missing plugins listed, so they
            #   can be found and reported.
            project_name = self.get_project_name()
            for plugin_id, records in records_by_plugin_id.items():
                self.add_containers([
                    container
                    for record in records
                    if (container := container_from_host_record(
                        record, plugin_id, project_name
                    )) is not None
                ])
        finally:
            self._collection_shared_data = None

    def _get_host_records_by_plugin_id(
        self
    ) -> dict[str, list[dict[str, Any]]]:
        """Containers listed by the host, by loader identifier.

        The host lists containers once for all plugins.
        """
        get_containers = getattr(self._host, "get_containers", None)
        if get_containers is None:
            return {}

        try:
            records = list(get_containers())
        except Exception:
            self.log.error("Failed to get containers from host", exc_info=True)
            return {}

        records_by_plugin_id = collections.defaultdict(list)
        for record in records:
            plugin_id = record.get("loader")
            if plugin_id:
                records_by_plugin_id[plugin_id].append(record)
        return records_by_plugin_id
