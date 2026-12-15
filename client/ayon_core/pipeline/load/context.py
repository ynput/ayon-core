from __future__ import annotations

import collections
import contextlib
import copy
import functools
import os
import typing
from typing import Any, Callable, Iterable, Union

import ayon_api

from ayon_core.lib import Logger
from ayon_core.settings import get_project_settings
from ayon_core.pipeline.anatomy import Anatomy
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
from .utils import (
    HeroVersionType,
    get_representation_contexts_by_ids,
    get_representation_path_with_anatomy,
)

VersionSpec = Union[int, HeroVersionType]

if typing.TYPE_CHECKING:
    import logging

    from ayon_core.host import AbstractHost


def _operation(operation: str):
    """Run a public 'LoadContext' method as one load operation.

    Args:
        operation (str): Name of the operation passed to the host's
            'load_operation', "load", "update", "remove" or "switch".
    """
    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            with self._operation_scope(operation):
                return method(self, *args, **kwargs)
        return wrapper
    return decorator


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
        self._operation_shared_data: dict[str, Any] | None = None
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
            existing = self._containers.get(container.id)
            if existing is container:
                continue
            if existing is not None:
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

    @property
    def operation_shared_data(self) -> dict[str, Any]:
        """Data shared between load plugins during one operation.

        An operation is one call of 'load_representations',
            'change_representations', 'update_containers',
            'remove_containers' or 'switch_containers', with the calls
            plugins make on the load context meanwhile, e.g. a layout that
            loads its elements. Keep data items share here, e.g. a
            CreateContext, instead of on the plugin. The data are cleared
            when the operation finishes, so they can't get stale.

        Raises:
            UnavailableSharedData: When used outside of an operation.

        Returns:
            dict[str, Any]: Shared data.

        """
        if self._operation_shared_data is None:
            raise UnavailableSharedData(
                "Shared data are available only during a load operation."
            )
        return self._operation_shared_data

    @contextlib.contextmanager
    def _operation_scope(self, operation: str):
        """Scope of one operation, entered once also for nested calls.

        The host's 'load_operation' wraps the operation, e.g. to make it
            one undo step. Nested calls run in the outermost operation.
        """
        if self._operation_shared_data is not None:
            yield
            return

        self._operation_shared_data = {}
        try:
            load_operation = getattr(self._host, "load_operation", None)
            if load_operation is None:
                yield
            else:
                with load_operation(operation):
                    yield
        finally:
            self._operation_shared_data = None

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

    @_operation("load")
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

        if load_items:
            defaults = plugin.get_default_options(
                [item.context for item in load_items]
            )
            for item in load_items:
                item.options = {**defaults, **item.options}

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

    @_operation("update")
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
        replaced = False

        def _update_batch(plugin, plugin_items):
            nonlocal replaced
            batch_results = plugin.update_batch(plugin_items)
            for batch_result in batch_results:
                if not batch_result.success:
                    continue
                container, context = batch_result.item
                if container in batch_result.containers:
                    container.set_representation(
                        context.project_name, context.representation_id
                    )
                else:
                    replaced = True
            return batch_results

        result = self._run_per_plugin(
            list(items), lambda item: item[0], _update_batch
        )
        if replaced:
            # Updates replaced containers, list the scene again
            self.reset_containers()
        return result

    def container_from_host_record(
        self, record: dict[str, Any]
    ) -> ContainerItem | None:
        """Container from a record listed by 'host.get_containers()'.

        Lets callers that already have host records, e.g. the scene
            inventory, use LoadContext without collecting again.

        Args:
            record (dict[str, Any]): Container record.

        Returns:
            ContainerItem | None: Container, or None when the record has
                no valid representation id.

        """
        return container_from_host_record(
            record, record.get("loader") or "", self.get_project_name()
        )

    @_operation("update")
    def update_containers(
        self,
        containers: Iterable[ContainerItem],
        version: VersionSpec | list[VersionSpec] = -1,
    ) -> LoadResult:
        """Update containers to another version of their product.

        Entities of all containers are queried together, a few requests per
            project instead of several per container. Each container is
            updated by the plugin that loaded it.

        Args:
            containers (Iterable[ContainerItem]): Containers to update.
            version (VersionSpec | list[VersionSpec]): '-1' for the latest
                version, 'HeroVersionType' for the hero version or a version
                number. A list sets the version per container.

        Returns:
            LoadResult: Result per container, in order of containers.

        """
        containers = list(containers)
        if isinstance(version, list):
            versions = version
            if len(versions) != len(containers):
                raise ValueError(
                    f"Got {len(versions)} versions"
                    f" for {len(containers)} containers"
                )
        else:
            versions = [version] * len(containers)

        indexes_by_project = collections.defaultdict(list)
        for index, container in enumerate(containers):
            indexes_by_project[container.project_name].append(index)

        results: list[LoadItemResult | None] = [None] * len(containers)
        update_indexes = []
        update_items = []
        for project_name, indexes in indexes_by_project.items():
            contexts_by_index = self._get_update_contexts(
                project_name,
                {index: (containers[index], versions[index])
                 for index in indexes},
            )
            for index in indexes:
                context = contexts_by_index.get(index)
                if isinstance(context, str):
                    results[index] = LoadItemResult(
                        containers[index], error=context
                    )
                    continue
                update_indexes.append(index)
                update_items.append((containers[index], context))

        update_result = self.change_representations(update_items)
        for index, item_result in zip(update_indexes, update_result.items):
            results[index] = item_result
        return LoadResult(results)

    def _get_update_contexts(
        self,
        project_name: str,
        items_by_index: dict[int, tuple[ContainerItem, VersionSpec]],
    ) -> dict[int, RepresentationContext | str]:
        """Contexts to update containers to, or an error message.

        Uses the same number of requests for any number of containers.
        """
        output: dict[int, RepresentationContext | str] = {}
        repre_ids = {
            container.representation_id
            for container, _ in items_by_index.values()
        }
        current_repres_by_id = {
            repre["id"]: repre
            for repre in ayon_api.get_representations(
                project_name,
                representation_ids=repre_ids,
                fields={"id", "name", "versionId"},
            )
        }
        current_version_ids = {
            repre["versionId"] for repre in current_repres_by_id.values()
        }
        current_versions_by_id = {
            version["id"]: version
            for version in ayon_api.get_versions(
                project_name,
                version_ids=current_version_ids,
                fields={"id", "productId"},
            )
        }

        # Product id and the wanted version per item
        wanted_by_index = {}
        for index, (container, version) in items_by_index.items():
            repre = current_repres_by_id.get(container.representation_id)
            current_version = None
            if repre is not None:
                current_version = current_versions_by_id.get(
                    repre["versionId"]
                )
            if current_version is None:
                output[index] = (
                    f"Representation '{container.representation_id}'"
                    " was not found"
                )
                continue
            wanted_by_index[index] = (
                current_version["productId"], version, repre["name"]
            )

        product_ids = {product_id for product_id, _, _ in
                       wanted_by_index.values()}
        latest_product_ids = set()
        hero_product_ids = set()
        version_numbers = set()
        for product_id, version, _ in wanted_by_index.values():
            if isinstance(version, HeroVersionType):
                hero_product_ids.add(product_id)
            elif version == -1:
                latest_product_ids.add(product_id)
            else:
                version_numbers.add(int(version))

        target_versions = {}
        if latest_product_ids:
            for product_id, version_entity in ayon_api.get_last_versions(
                project_name, latest_product_ids
            ).items():
                if version_entity:
                    target_versions[(product_id, -1)] = version_entity
        if hero_product_ids:
            for version_entity in ayon_api.get_hero_versions(
                project_name, product_ids=hero_product_ids
            ):
                key = (version_entity["productId"], "hero")
                target_versions[key] = version_entity
        if version_numbers:
            for version_entity in ayon_api.get_versions(
                project_name,
                product_ids=product_ids,
                versions=version_numbers,
            ):
                key = (version_entity["productId"], version_entity["version"])
                target_versions[key] = version_entity

        products_by_id = {
            product["id"]: product
            for product in ayon_api.get_products(
                project_name, product_ids=product_ids
            )
        }
        folders_by_id = {
            folder["id"]: folder
            for folder in ayon_api.get_folders(
                project_name,
                folder_ids={
                    product["folderId"] for product in products_by_id.values()
                },
            )
        }

        # Representation names to look for, with aliases per plugin
        names_by_index = {}
        for index, (_, _, repre_name) in wanted_by_index.items():
            container = items_by_index[index][0]
            names = [repre_name]
            plugin = self.get_plugin(container.load_plugin_identifier)
            if plugin is not None:
                names.extend(
                    plugin.get_representation_name_aliases(repre_name) or []
                )
            names_by_index[index] = names

        version_by_index = {}
        for index, (product_id, version, _) in wanted_by_index.items():
            if isinstance(version, HeroVersionType):
                key = (product_id, "hero")
            elif version == -1:
                key = (product_id, -1)
            else:
                key = (product_id, int(version))
            version_entity = target_versions.get(key)
            if version_entity is None:
                output[index] = "Failed to find matching version"
                continue
            version_by_index[index] = version_entity

        repres_by_key = {}
        if version_by_index:
            for repre in ayon_api.get_representations(
                project_name,
                version_ids={v["id"] for v in version_by_index.values()},
                representation_names={
                    name
                    for index in version_by_index
                    for name in names_by_index[index]
                },
            ):
                repres_by_key[(repre["versionId"], repre["name"])] = repre

        project_entity = ayon_api.get_project(project_name)
        anatomy = Anatomy(project_name, project_entity=project_entity)
        path_errors_by_repre_id: dict[str, str | None] = {}
        for index, version_entity in version_by_index.items():
            names = names_by_index[index]
            new_repre = next(
                (
                    repres_by_key[(version_entity["id"], name)]
                    for name in names
                    if (version_entity["id"], name) in repres_by_key
                ),
                None,
            )
            if new_repre is None:
                output[index] = (
                    f"Representation '{names[0]}' wasn't found"
                    " on requested version"
                )
                continue

            product_entity = products_by_id[version_entity["productId"]]
            context = RepresentationContext(
                project_entity=project_entity,
                folder_entity=folders_by_id[product_entity["folderId"]],
                product_entity=product_entity,
                version_entity=version_entity,
                representation_entity=new_repre,
            )
            repre_id = new_repre["id"]
            if repre_id not in path_errors_by_repre_id:
                path = get_representation_path_with_anatomy(
                    new_repre, anatomy
                )
                path_errors_by_repre_id[repre_id] = (
                    None if path and os.path.exists(path)
                    else f"Path {path} doesn't exist"
                )
            path_error = path_errors_by_repre_id[repre_id]
            if path_error:
                output[index] = path_error
                continue
            output[index] = context
        return output

    @_operation("remove")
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
        """Check if container can be switched to a load plugin.

        Args:
            identifier: Load plugin identifier.
            container (ContainerItem): Container to check.

        Returns:
            bool: True if container can be switched, False otherwise.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        if container.load_plugin_identifier == plugin.identifier:
            return True
        return plugin.can_switch_container(container)

    @_operation("switch")
    def switch_containers(
        self,
        identifier: str,
        items: Iterable[tuple[ContainerItem, RepresentationContext]],
    ) -> LoadResult:
        """Switch containers to representations loaded by a load plugin.

        The target plugin decides what happens with each container, also
            with its own containers, see 'LoadPlugin.switch'.

        Args:
            identifier (str): Identifier of the target load plugin.
            items (Iterable[tuple[ContainerItem, RepresentationContext]]):
                Containers with the representation to switch to.

        Returns:
            LoadResult: Result per item, in order of items.

        """
        plugin = self._get_plugin_by_identifier(identifier, validate=True)
        items = list(items)
        results: list[LoadItemResult | None] = [None] * len(items)
        switch_indexes = []
        for index, item in enumerate(items):
            container, context = item
            if not plugin.is_representation_compatible(context):
                results[index] = LoadItemResult(
                    item,
                    error=(
                        f"'{identifier}' can't load"
                        f" '{context.representation_name}'"
                        f" of '{context.product_name}'"
                    ),
                )
            elif not self.can_switch_container(identifier, container):
                results[index] = LoadItemResult(
                    item, error=f"'{identifier}' can't switch the container"
                )
            else:
                switch_indexes.append(index)

        switch_results = self._call_batch(
            plugin,
            plugin.switch_batch,
            [items[index] for index in switch_indexes],
        )
        new_containers = []
        for index, item_result in zip(switch_indexes, switch_results):
            results[index] = item_result
            if not item_result.success:
                continue
            old_container, context = item_result.item
            if old_container in item_result.containers:
                old_container.set_representation(
                    context.project_name, context.representation_id
                )
            # The plugin may have converted the old container in place
            if self._containers is not None:
                self._containers.pop(old_container.id, None)
            new_containers.extend(item_result.containers)
        self.add_containers(new_containers)
        return LoadResult(results)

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
            if plugin.__name__ in plugins_by_id:
                self.log.warning(
                    f"Legacy loader '{plugin.__name__}' is skipped, a load"
                    " plugin has the same identifier."
                )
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
