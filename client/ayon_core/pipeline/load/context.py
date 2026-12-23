from __future__ import annotations

import collections
import contextlib
import copy
import dataclasses
import functools
import os
import typing
import uuid
from typing import Any, Callable, Iterable, Union

import ayon_api

from ayon_core.lib import Logger
from ayon_core.lib.events import emit_event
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
    UpdateItem,
    RemoveItem,
    LoadItemResult,
    LoadResult,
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
        operation (str): Name of the operation passed to the plugins'
            'operation_scope', "load", "update" or "remove".
    """
    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            with self._operation_scope(operation):
                return method(self, *args, **kwargs)
        return wrapper
    return decorator


def _fill_results(
    results: list[LoadItemResult | None],
    batch_results: Iterable[LoadItemResult],
) -> list[LoadItemResult]:
    """Results with the missing ones taken in order from the batch."""
    batch_results = iter(batch_results)
    return [
        next(batch_results) if result is None else result
        for result in results
    ]


def _get_load_instance_ids(
    load_instance_ids: list[list[str]] | None, count: int
) -> list[list[str]]:
    """Load instance ids per container, empty lists when not passed."""
    if load_instance_ids is None:
        return [[] for _ in range(count)]
    if len(load_instance_ids) != count:
        raise ValueError(
            f"Got {len(load_instance_ids)} load instance id lists"
            f" for {count} containers"
        )
    return [list(ids) for ids in load_instance_ids]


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
        self._operation: str | None = None
        self._operation_stack: contextlib.ExitStack | None = None
        self._operation_scopes: set[Callable] = set()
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
        return self.get_plugins().get(identifier)

    def _add_containers(self, containers: list[ContainerItem]) -> None:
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

        Plugins list their containers themselves. Keep a scene scan here,
            e.g. in a host's base plugin, so other plugins reuse it instead
            of scanning again. The data are cleared when the collection
            finishes, so they can't get stale.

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
            'change_representations', 'update_containers' or
            'remove_containers', with the calls plugins make on the load
            context meanwhile, e.g. a layout that loads its elements. Keep
            data items share here, e.g. a CreateContext, instead of on the
            plugin. The data are cleared when the operation finishes, so
            they can't get stale.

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

        Plugin scopes entered during the operation are left when it
            finishes, see '_enter_plugin_scope'. Nested calls run in the
            outermost operation. Emits 'containers.changed' at the end, so
            tools that show containers know they may be out of date.
        """
        if self._operation_shared_data is not None:
            yield
            return

        self._operation_shared_data = {}
        self._operation = operation
        try:
            with contextlib.ExitStack() as stack:
                self._operation_stack = stack
                yield
        finally:
            self._operation_shared_data = None
            self._operation = None
            self._operation_stack = None
            self._operation_scopes = set()
            emit_event("containers.changed", {"operation": operation})

    def _enter_plugin_scope(self, plugin: LoadPlugin) -> None:
        """Enter the plugin's 'operation_scope' once per operation.

        Plugins with the same implementation share one scope.
        """
        if self._operation_stack is None:
            return
        scope = type(plugin).operation_scope
        if (
            scope is LoadPlugin.operation_scope
            or scope in self._operation_scopes
        ):
            return
        self._operation_scopes.add(scope)
        self._operation_stack.enter_context(
            plugin.operation_scope(self._operation)
        )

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
        plugin = self.get_plugin(identifier)
        if plugin is None:
            raise ValueError(f"Load plugin '{identifier}' not found")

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

            error = self.get_compatibility_error(plugin, item.context)
            if error:
                results.append(LoadItemResult(item, error=error))
                continue
            load_items.append(item)
            results.append(None)

        if load_items:
            defaults = plugin.get_default_options(
                [item.context for item in load_items]
            )
            for item in load_items:
                item.options = {**defaults, **item.options}

        batch_results = self._call_batch(plugin, plugin.load, load_items)
        result = LoadResult(_fill_results(results, batch_results))
        if self._containers is not None and any(
            self._containers.setdefault(container.id, container)
            is not container
            for container in result.containers
        ):
            # A plugin returned a container that exists already and got
            #   another load instance, list the scene again
            self.reset_containers()
        return result

    @_operation("update")
    def change_representations(
        self,
        items: Iterable[UpdateItem],
    ) -> LoadResult:
        """Update containers to other representations.

        Each container is updated by the plugin that loaded it. Items whose
            representation the plugin can't load fail.

        Args:
            items (Iterable[UpdateItem]): Containers with the
                representation to update to.

        Returns:
            LoadResult: Result per item, in order of items.

        """
        results = []
        update_items = []
        for item in items:
            plugin = self.get_plugin(item.container.load_plugin_identifier)
            error = None
            if plugin is not None:
                error = self.get_compatibility_error(plugin, item.context)
            if error:
                results.append(LoadItemResult(item, error=error))
                continue
            results.append(None)
            update_items.append(item)
        update_results = self._update_representations(update_items)
        return LoadResult(_fill_results(results, update_results))

    @staticmethod
    def get_compatibility_error(
        plugin: LoadPlugin, context: RepresentationContext
    ) -> str | None:
        """Why the plugin can't load the representation, None if it can."""
        if plugin.is_representation_compatible(context):
            return None
        return (
            f"'{plugin.identifier}' can't load"
            f" '{context.representation_name}' of '{context.product_name}'"
        )

    def _update_representations(
        self, items: list[UpdateItem]
    ) -> list[LoadItemResult]:
        """Update containers without checking if the plugin is compatible.

        A new version of a loaded product is not checked, settings may have
            changed since it was loaded.
        """
        replaced = False

        def _update(plugin, plugin_items):
            nonlocal replaced
            batch_results = plugin.update(plugin_items)
            for batch_result in batch_results:
                if not batch_result.success:
                    continue
                item = batch_result.item
                container = item.container
                if (
                    not item.load_instance_ids
                    and container in batch_result.containers
                ):
                    container.project_name = item.context.project_name
                    container.representation_id = (
                        item.context.representation_id
                    )
                else:
                    replaced = True
            return batch_results

        result = self._run_per_plugin(items, _update)
        if replaced:
            # Updates replaced containers or moved load instances to other
            #   containers, list the scene again
            self.reset_containers()
        return result.items

    @_operation("update")
    def update_containers(
        self,
        containers: Iterable[ContainerItem],
        version: VersionSpec | list[VersionSpec] = -1,
        load_instance_ids: list[list[str]] | None = None,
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
            load_instance_ids (list[list[str]] | None): Load instances to
                update per container. An empty list updates the whole
                container.

        Returns:
            LoadResult: Result per container, in order of containers. The
                'item' of each result is the container.

        """
        containers = list(containers)
        load_instance_ids = _get_load_instance_ids(
            load_instance_ids, len(containers)
        )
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

        contexts_by_index = {}
        for project_name, indexes in indexes_by_project.items():
            contexts_by_index.update(self._get_update_contexts(
                project_name,
                {index: (containers[index], versions[index])
                 for index in indexes},
            ))

        results = []
        update_items = []
        for index, container in enumerate(containers):
            context = contexts_by_index[index]
            if isinstance(context, str):
                results.append(LoadItemResult(container, error=context))
                continue
            results.append(None)
            update_items.append(
                UpdateItem(container, context, load_instance_ids[index])
            )

        update_results = self._update_representations(update_items)
        return LoadResult([
            dataclasses.replace(result, item=container)
            for container, result in zip(
                containers, _fill_results(results, update_results)
            )
        ])

    def _get_update_contexts(
        self,
        project_name: str,
        items_by_index: dict[int, tuple[ContainerItem, VersionSpec]],
    ) -> dict[int, RepresentationContext | str]:
        """Contexts to update containers to, or an error message.

        Uses the same number of requests for any number of containers.
        """
        output: dict[int, RepresentationContext | str] = {}
        repre_ids = set()
        for container, _ in items_by_index.values():
            # The server refuses the whole query for one invalid id
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                uuid.UUID(container.representation_id)
                repre_ids.add(container.representation_id)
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
        load_instance_ids: list[list[str]] | None = None,
    ) -> LoadResult:
        """Remove containers with their content from the scene.

        Each container is removed by the plugin that loaded it.

        Args:
            containers (Iterable[ContainerItem]): Containers to remove.
            load_instance_ids (list[list[str]] | None): Load instances to
                remove per container. An empty list removes the whole
                container.

        Returns:
            LoadResult: Result per container, in order of containers.

        """
        containers = list(containers)
        load_instance_ids = _get_load_instance_ids(
            load_instance_ids, len(containers)
        )
        result = self._run_per_plugin(
            [
                RemoveItem(container, ids)
                for container, ids in zip(containers, load_instance_ids)
            ],
            lambda plugin, plugin_items: plugin.remove(plugin_items),
        )
        if any(load_instance_ids):
            # The plugin may have kept or removed the containers
            self.reset_containers()
        elif self._containers is not None:
            for container, item_result in zip(containers, result.items):
                if item_result.success:
                    self._containers.pop(container.id, None)
        return LoadResult([
            dataclasses.replace(item_result, item=container)
            for container, item_result in zip(containers, result.items)
        ])

    def _run_per_plugin(
        self,
        items: list[UpdateItem | RemoveItem],
        run_batch: Callable[[LoadPlugin, list[Any]], list[LoadItemResult]],
    ) -> LoadResult:
        """Call a batch method once per plugin that owns the containers.

        Items that name load instances the container does not have fail
            without calling the plugin.
        """
        results = [None] * len(items)
        items_by_plugin_id = collections.defaultdict(list)
        for index, item in enumerate(items):
            container = item.container
            missing_ids = set(item.load_instance_ids)
            if missing_ids:
                missing_ids -= {
                    load_instance.id
                    for load_instance in container.load_instances
                }
            if missing_ids:
                results[index] = LoadItemResult(
                    item,
                    error=(
                        f"Container '{container.label}' has no load instances"
                        f" {', '.join(sorted(missing_ids))}"
                    ),
                )
                continue
            plugin_id = container.load_plugin_identifier
            items_by_plugin_id[plugin_id].append((index, item))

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
            self._enter_plugin_scope(plugin)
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

        self._plugins_discovered = True
        self._plugins = plugins_by_id

    def _collect_containers(self) -> None:
        self._containers = {}
        self._collection_shared_data = {}
        try:
            for plugin_id, plugin in self.get_plugins().items():
                try:
                    containers = plugin.collect_containers()
                except Exception:
                    self.log.warning(
                        f"Failed to collect containers of '{plugin_id}'",
                        exc_info=True,
                    )
                    continue
                self._add_containers(containers or [])
        finally:
            self._collection_shared_data = None
