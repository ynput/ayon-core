from __future__ import annotations

import sys
import traceback
import inspect
import collections
import threading
import uuid
from dataclasses import dataclass
from typing import Optional, Callable, Any

import ayon_api

from ayon_core.lib import NestedCacheItem, Logger, filter_profiles
from ayon_core.pipeline.actions import (
    LoaderActionsContext,
    LoaderActionSelection,
    LoaderActionTriggerInfo,
    SelectionEntitiesCache,
)
from ayon_core.pipeline.load import (
    discover_loader_plugins,
    ProductLoaderPlugin,
    filter_repre_contexts_by_loader,
    get_loader_identifier,
    load_with_repre_context,
    load_with_product_context,
    load_with_product_contexts,
    LoadError,
    IncompatibleLoaderError,
)
from ayon_core.tools.browser.abstract import (
    ActionItem,
    ActionAlternativeItem,
    DefaultActionTrigger,
    LoadersGrouping,
)

ACTIONS_MODEL_SENDER = "actions.model"
LOADER_PLUGIN_ID = "__loader_plugin__"
# Alternative launch of loader plugins showing options dialog
LOADER_OPTIONS_LAUNCH_ID = "options"
NOT_SET = object()


def _format_traceback_if_needed(exc: Exception) -> Optional[str]:
    """Format the current exception's traceback, unless it's a LoadError.

    A ``LoadError`` is raised deliberately by a loader to show a clean
    message to the user, so its traceback isn't useful and is skipped.
    """
    if isinstance(exc, LoadError):
        return None
    exc_type, exc_value, exc_traceback = sys.exc_info()
    return "".join(
        traceback.format_exception(exc_type, exc_value, exc_traceback)
    )


@dataclass
class DefaultAction:
    """Action set in settings to run on a double click or space bar.

    Attributes:
        names (list[str]): Action names as filled in the settings,
            in order of preference.
        item (ActionItem | None): Action item of the first available
            action, None if none of them is available for the version.

    """
    names: list[str]
    item: ActionItem | None


def find_action_item_by_name(
    action_items: list[ActionItem], name: str
) -> ActionItem | None:
    """Find the action item an admin refers to by a name in settings.

    The name is compared case insensitively with the menu label of the
    action, the submenu label (e.g. 'Open file') or the full label of
    a submenu entry (e.g. 'Open file / exr'), the loader action
    identifier and the loader plugin name. A loader entry also matches
    its label in the ungrouped menu, e.g. 'Load image (exr)'. When more
    actions match, e.g. all representations of a submenu, the first one
    in the context menu order is used.

    Args:
        action_items (list[ActionItem]): Available action items, with
            loaders grouped by 'LoadersGrouping.GROUPED'.
        name (str): Action name from settings.

    Returns:
        ActionItem | None: Matching action item.

    """
    name = name.strip().lower()
    if not name:
        return None

    for action_item in sorted(
        action_items,
        key=lambda item: (
            item.order, item.group_label or item.label, item.label
        ),
    ):
        names = {action_item.group_label, action_item.full_label}
        if action_item.identifier != LOADER_PLUGIN_ID:
            names.add(action_item.identifier)
        elif action_item.data:
            names.add(action_item.data.get("loader"))
            if action_item.group_label:
                names.add(
                    f"{action_item.group_label} ({action_item.label})"
                )
        if name in {value.lower() for value in names if value}:
            return action_item
    return None


class LoaderActionsModel:
    """Model for loader actions.

    TODOs:
        Deprecate 'qargparse' usage in loaders and implement conversion
            of 'ActionItem' to data (and 'from_data').
        Use controller to get entities -> possible only when
            loaders are able to handle AYON vs. OpenPype logic.
        Add missing site sync logic, and if possible remove it from loaders.
        Implement loader actions to replace load plugins.
        Ask loader actions to return action items instead of guessing them.
    """

    # Cache loader plugins for some time
    # NOTE Set to '0' for development
    loaders_cache_lifetime = 30

    def __init__(self, controller):
        self._log = Logger.get_logger(self.__class__.__name__)
        self._controller = controller
        self._current_context_project = NOT_SET
        self._loaders_by_identifier = NestedCacheItem(
            levels=1, lifetime=self.loaders_cache_lifetime)
        self._product_loaders = NestedCacheItem(
            levels=1, lifetime=self.loaders_cache_lifetime)
        self._repre_loaders = NestedCacheItem(
            levels=1, lifetime=self.loaders_cache_lifetime)
        self._loader_actions = LoaderActionsContext()
        # Entities can be prefetched from a background thread
        self._lock = threading.Lock()

        self._projects_cache = NestedCacheItem(levels=1, lifetime=60)
        self._folders_cache = NestedCacheItem(levels=2, lifetime=300)
        self._tasks_cache = NestedCacheItem(levels=2, lifetime=300)
        self._products_cache = NestedCacheItem(levels=2, lifetime=300)
        self._versions_cache = NestedCacheItem(levels=2, lifetime=1200)
        self._representations_cache = NestedCacheItem(levels=2, lifetime=1200)
        self._repre_parents_cache = NestedCacheItem(levels=2, lifetime=1200)

    def reset(self):
        """Reset the model with all cached items."""

        self._current_context_project = NOT_SET
        self._loaders_by_identifier.reset()
        self._product_loaders.reset()
        self._repre_loaders.reset()
        self._loader_actions.reset()

        self._folders_cache.reset()
        self._tasks_cache.reset()
        self._products_cache.reset()
        self._versions_cache.reset()
        self._representations_cache.reset()
        self._repre_parents_cache.reset()

    def warm_up(self, project_name: str) -> None:
        """Discover loader and loader action plugins.

        Plugin discovery is the slowest part of the first context menu
        for a project.

        Warning:
            Must be called from the main thread, plugin discovery executes
                host plugin modules which may use host APIs.

        Args:
            project_name (str): Project name.

        """
        with self._lock:
            self._get_loaders(project_name)
            self._loader_actions.prepare_plugins()

    def prefetch_versions_context(
        self, project_name: str, version_ids: set[str]
    ) -> None:
        """Cache entities needed for version action items.

        Only queries the server, so it is safe to call from a background
        thread.

        Args:
            project_name (str): Project name.
            version_ids (set[str]): Version ids.

        """
        with self._lock:
            self._contexts_for_versions(project_name, version_ids)

    def get_action_items(
        self,
        project_name: str,
        entity_ids: set[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        """Action items for the selected entities.

        Args:
            project_name (str): Project name.
            entity_ids (set[str]): Selected entity ids.
            entity_type (str): Selected entity type.
            loaders_grouping (LoadersGrouping): Whether the items of a
                loader that loads per representation are grouped under
                the loader label, with the representation name as item
                label.

        Returns:
            list[ActionItem]: List of action items.

        """
        # Wait for a running prefetch instead of doing the same work twice
        with self._lock:
            return self._get_action_items(
                project_name, entity_ids, entity_type, loaders_grouping
            )

    def _get_action_items(
        self,
        project_name: str,
        entity_ids: set[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        version_context_by_id = {}
        repre_context_by_id = {}
        if entity_type == "representation":
            (
                version_context_by_id,
                repre_context_by_id
            ) = self._contexts_for_representations(project_name, entity_ids)

        if entity_type == "version":
            (
                version_context_by_id,
                repre_context_by_id
            ) = self._contexts_for_versions(project_name, entity_ids)

        action_items = self._get_action_items_for_contexts(
            project_name,
            version_context_by_id,
            repre_context_by_id,
            loaders_grouping,
        )
        action_items.extend(self._get_loader_action_items(
            project_name,
            entity_ids,
            entity_type,
            version_context_by_id,
            repre_context_by_id,
        ))
        return action_items

    def get_default_action(
        self,
        project_name: str,
        version_id: str,
        trigger: DefaultActionTrigger,
    ) -> DefaultAction | None:
        """Find the action to run on a double click or space bar.

        The action is defined by profiles in
        'ayon+settings://core/tools/browser/default_action_profiles'.

        Args:
            project_name (str): Project name.
            version_id (str): Version id.
            trigger (DefaultActionTrigger): What the user did.

        Returns:
            DefaultAction | None: None if no action is set for
                the trigger.

        """
        browser_settings = (
            self._controller.get_project_settings(project_name)
            ["core"]["tools"]["browser"]
        )
        profiles = browser_settings["default_action_profiles"]
        if not profiles:
            self._log.debug(
                "Default action (%s): no profiles in settings of"
                " project '%s'.",
                trigger, project_name,
            )
            return None

        with self._lock:
            version_contexts, _ = self._contexts_for_versions(
                project_name, {version_id}
            )
            context = version_contexts.get(version_id)
            if context is None:
                self._log.debug(
                    "Default action (%s): version '%s' was not found.",
                    trigger, version_id,
                )
                return None

            task_name = task_type = None
            task_id = context["version"].get("taskId")
            if task_id:
                for task_entity in self._get_tasks(project_name, {task_id}):
                    task_name = task_entity["name"]
                    task_type = task_entity["taskType"]

            product_entity = context["product"]
            filter_data = {
                "host_names": self._controller.get_host_name(),
                "task_types": task_type,
                "task_names": task_name,
                "product_base_types": product_entity["productBaseType"],
            }
            profile = filter_profiles(
                profiles, filter_data, logger=self._log
            )
            if not profile:
                self._log.debug(
                    "Default action (%s): no profile matches %s.",
                    trigger, filter_data,
                )
                return None

            action_names = [
                name.strip()
                for name in profile[f"{trigger}_actions"]
                if name.strip()
            ]
            if not action_names:
                self._log.debug(
                    "Default action (%s): matching profile has no"
                    " actions set for %s.",
                    trigger, filter_data,
                )
                return None

            # Group all loaders so the names in settings match no matter
            #   how the user groups loaders in the context menu
            action_items = self._get_action_items(
                project_name,
                {version_id},
                "version",
                LoadersGrouping.GROUPED,
            )
        # Names are in order of preference, use the first available
        action_item = None
        for action_name in action_names:
            action_item = find_action_item_by_name(action_items, action_name)
            if action_item is not None:
                break
        self._log.debug(
            "Default action (%s): preferred %s, available %s, using %s.",
            trigger,
            action_names,
            sorted({item.full_label for item in action_items}),
            None if action_item is None else repr(action_item.full_label),
        )
        return DefaultAction(action_names, action_item)

    def trigger_default_action(
        self,
        project_name: str,
        version_id: str,
        trigger: DefaultActionTrigger,
    ) -> bool:
        """Trigger the action set for a double click or space bar.

        Triggers event "default_action.triggered" so the UI can tell
        the user what happened, the action itself may not show anything.

        Args:
            project_name (str): Project name.
            version_id (str): Version id.
            trigger (DefaultActionTrigger): What the user did.

        Returns:
            bool: False if no action is set for the trigger.

        """
        default_action = self.get_default_action(
            project_name, version_id, trigger
        )
        if default_action is None:
            return False

        action_item = default_action.item
        self._controller.emit_event(
            "default_action.triggered",
            {
                "project_name": project_name,
                "version_id": version_id,
                "trigger": trigger,
                "action_names": default_action.names,
                "action_label": (
                    None if action_item is None else action_item.full_label
                ),
            },
            ACTIONS_MODEL_SENDER,
        )
        if action_item is not None:
            self.trigger_action_item(
                identifier=action_item.identifier,
                project_name=project_name,
                selected_ids={version_id},
                selected_entity_type="version",
                data=action_item.data,
                options={},
                form_values={},
                alternative_identifier=None,
            )
        return True

    def trigger_action_item(
        self,
        identifier: str,
        project_name: str,
        selected_ids: set[str],
        selected_entity_type: str,
        data: Optional[dict[str, Any]],
        options: dict[str, Any],
        form_values: dict[str, Any],
        alternative_identifier: str | None,
    ):
        """Trigger action by identifier.

        Triggers the action by identifier for given contexts.

        Triggers events "load.started" and "load.finished". Finished event
            also contains "error_info" key with error information if any
            happened.

        Args:
            identifier (str): Plugin identifier.
            project_name (str): Project name.
            selected_ids (set[str]): Selected entity ids.
            selected_entity_type (str): Selected entity type.
            data (Optional[dict[str, Any]]): Additional action item data.
            options (dict[str, Any]): Loader option values.
            form_values (dict[str, Any]): Form values.
            alternative_identifier (str | None): Identifier of alternative
                launch used to launch the action.

        """
        event_data = {
            "identifier": identifier,
            "project_name": project_name,
            "selected_ids": list(selected_ids),
            "selected_entity_type": selected_entity_type,
            "data": data,
            "alternative_identifier": alternative_identifier,
            "id": uuid.uuid4().hex,
        }
        self._controller.emit_event(
            "load.started",
            event_data,
            ACTIONS_MODEL_SENDER,
        )
        if identifier != LOADER_PLUGIN_ID:
            result = None
            crashed = False
            try:
                result = self._loader_actions.execute_action(
                    identifier=identifier,
                    selection=LoaderActionSelection(
                        project_name,
                        selected_ids,
                        selected_entity_type,
                    ),
                    data=data,
                    form_values=form_values,
                    trigger_info=LoaderActionTriggerInfo(
                        alternative_identifier=alternative_identifier,
                    ),
                )

            except Exception:
                crashed = True
                self._log.warning(
                    f"Failed to execute action '{identifier}'",
                    exc_info=True,
                )

            event_data["result"] = result
            event_data["crashed"] = crashed
            self._controller.emit_event(
                "loader.action.finished",
                event_data,
                ACTIONS_MODEL_SENDER,
            )
            return

        loader = self._get_loader_by_identifier(
            project_name, data["loader"]
        )
        entity_type = data["entity_type"]
        entity_ids = data["entity_ids"]
        if entity_type == "version":
            error_info = self._trigger_version_loader(
                loader,
                options,
                project_name,
                entity_ids,
            )
        elif entity_type == "representation":
            error_info = self._trigger_representation_loader(
                loader,
                options,
                project_name,
                entity_ids,
            )
        else:
            raise NotImplementedError(
                f"Invalid entity type '{entity_type}' to trigger action item"
            )

        event_data["error_info"] = error_info
        self._controller.emit_event(
            "load.finished",
            event_data,
            ACTIONS_MODEL_SENDER,
        )

    def _get_current_context_project(self):
        """Get current context project name.

        The value is based on controller (host) and cached.

        Returns:
            Union[str, None]: Current context project.
        """

        if self._current_context_project is NOT_SET:
            context = self._controller.get_current_context()
            self._current_context_project = context["project_name"]
        return self._current_context_project

    def _get_action_label(self, loader, representation=None):
        """Pull label info from loader class.

        Args:
            loader (LoaderPlugin): Plugin class.
            representation (Optional[dict[str, Any]]): Representation data.

        Returns:
            str: Action label.
        """

        label = getattr(loader, "label", None)
        if label is None:
            label = loader.__name__
        if representation:
            # Add the representation as suffix
            label = "{} ({})".format(label, representation["name"])
        return label

    def _get_action_icon(self, loader):
        """Pull icon info from loader class.

        Args:
            loader (LoaderPlugin): Plugin class.

        Returns:
            IconBase | dict[str, Any] | None: Icon definition based on
                loader plugin.
        """

        icon = getattr(loader, "icon", None)
        # Support font-awesome icons using the `.icon` and `.color`
        # attributes on plug-ins.
        if isinstance(icon, str):
            icon = {
                "type": "awesome-font",
                "name": icon,
                "color": getattr(loader, "color", None) or "white"
            }
        return icon

    def _get_action_tooltip(self, loader):
        """Pull tooltip info from loader class.

        Args:
            loader (LoaderPlugin): Plugin class.

        Returns:
            str: Action tooltip.
        """

        # Add tooltip and statustip from Loader docstring
        return inspect.getdoc(loader)

    def _filter_loaders_by_tool_name(self, project_name, loaders):
        """Filter loaders by tool name.

        Tool names are based on AYON tools loader tool and library
        loader tool. The new tool merged both into one tool and the difference
        is based only on current project name.

        Args:
            project_name (str): Project name.
            loaders (list[LoaderPlugin]): List of loader plugins.

        Returns:
            list[LoaderPlugin]: Filtered list of loader plugins.
        """

        # Keep filtering by tool name
        # - if current context project name is same as project name we do
        #   expect the tool is used as AYON loader tool, otherwise
        #   as library loader tool.
        if project_name == self._get_current_context_project():
            tool_name = "loader"
        else:
            tool_name = "library_loader"
        filtered_loaders = []
        for loader in loaders:
            tool_names = getattr(loader, "tool_names", None)
            if (
                tool_names is None
                or "*" in tool_names
                or tool_name in tool_names
            ):
                filtered_loaders.append(loader)
        return filtered_loaders

    def _create_loader_action_item(
        self,
        loader,
        contexts,
        entity_ids,
        entity_type,
        group_by_loader,
        repre_name=None,
    ):
        label = self._get_action_label(loader)
        group_label = None
        if repre_name and group_by_loader:
            group_label = label
            label = repre_name
        elif repre_name:
            label = f"{label} ({repre_name})"
        options = loader.get_options(contexts)
        alternative_launch_items = []
        if options:
            alternative_launch_items.append(
                ActionAlternativeItem(LOADER_OPTIONS_LAUNCH_ID)
            )
        return ActionItem(
            LOADER_PLUGIN_ID,
            data={
                "entity_ids": entity_ids,
                "entity_type": entity_type,
                "loader": get_loader_identifier(loader),
            },
            label=label,
            group_label=group_label,
            icon=self._get_action_icon(loader),
            tooltip=self._get_action_tooltip(loader),
            order=loader.order,
            options=options,
            alternative_launch_items=alternative_launch_items,
        )

    def _get_loaders(self, project_name):
        """Loaders with loaded settings for a project.

        Questions:
            Project name is required because of settings. Should we actually
                pass in current project name instead of project name where
                we want to show loaders for?

        Returns:
            tuple[list[ProductLoaderPlugin], list[LoaderPlugin]]: Discovered
                loader plugins.
        """

        loaders_by_identifier_c = self._loaders_by_identifier[project_name]
        product_loaders_c = self._product_loaders[project_name]
        repre_loaders_c = self._repre_loaders[project_name]
        if loaders_by_identifier_c.is_valid:
            return product_loaders_c.get_data(), repre_loaders_c.get_data()

        # Get all representation->loader combinations available for the
        # index under the cursor, so we can list the user the options.
        available_loaders = self._filter_loaders_by_tool_name(
            project_name, discover_loader_plugins(project_name)
        )
        repre_loaders = []
        product_loaders = []
        loaders_by_identifier = {}
        for loader_cls in available_loaders:
            if not loader_cls.enabled:
                continue

            identifier = get_loader_identifier(loader_cls)
            loaders_by_identifier[identifier] = loader_cls
            if issubclass(loader_cls, ProductLoaderPlugin):
                product_loaders.append(loader_cls)
            else:
                repre_loaders.append(loader_cls)

        loaders_by_identifier_c.update_data(loaders_by_identifier)
        product_loaders_c.update_data(product_loaders)
        repre_loaders_c.update_data(repre_loaders)

        return product_loaders, repre_loaders

    def _get_loader_by_identifier(self, project_name, identifier):
        if not self._loaders_by_identifier[project_name].is_valid:
            self._get_loaders(project_name)
        loaders_by_identifier_c = self._loaders_by_identifier[project_name]
        loaders_by_identifier = loaders_by_identifier_c.get_data()
        return loaders_by_identifier.get(identifier)

    def _contexts_for_versions(self, project_name, version_ids):
        """Get contexts for given version ids.

        Prepare version contexts for 'ProductLoaderPlugin' and representation
        contexts for 'LoaderPlugin' for all children representations of
        given versions.

        This method is very similar to '_contexts_for_representations' but the
        queries of entities are called in a different order.

        Args:
            project_name (str): Project name.
            version_ids (Iterable[str]): Version ids.

        Returns:
            tuple[list[dict[str, Any]], list[dict[str, Any]]]: Version and
                representation contexts.
        """

        # TODO fix hero version
        version_context_by_id = {}
        repre_context_by_id = {}
        if not project_name and not version_ids:
            return version_context_by_id, repre_context_by_id

        all_repre_ids = set()
        for repre_ids in self._get_repre_ids_by_version_ids(
            project_name, version_ids
        ).values():
            all_repre_ids |= repre_ids
        # Fill caches of all entities with a single query, the queries
        #   below only fetch what is still missing (e.g. versions
        #   without representations)
        self._cache_representations_hierarchy(project_name, all_repre_ids)

        version_entities = self._get_versions(
            project_name, version_ids
        )
        version_entities_by_id = {}
        version_entities_by_product_id = collections.defaultdict(list)
        for version_entity in version_entities:
            version_id = version_entity["id"]
            product_id = version_entity["productId"]
            version_entities_by_id[version_id] = version_entity
            version_entities_by_product_id[product_id].append(version_entity)

        _product_ids = set(version_entities_by_product_id.keys())
        _product_entities = self._get_products(
            project_name, _product_ids
        )
        product_entities_by_id = {p["id"]: p for p in _product_entities}

        _folder_ids = {p["folderId"] for p in product_entities_by_id.values()}
        _folder_entities = self._get_folders(
            project_name, _folder_ids
        )
        folder_entities_by_id = {f["id"]: f for f in _folder_entities}

        project_entity = self._get_project(project_name)

        for version_id, version_entity in version_entities_by_id.items():
            product_id = version_entity["productId"]
            product_entity = product_entities_by_id[product_id]
            folder_id = product_entity["folderId"]
            folder_entity = folder_entities_by_id[folder_id]
            version_context_by_id[version_id] = {
                "project": project_entity,
                "folder": folder_entity,
                "product": product_entity,
                "version": version_entity,
            }

        repre_entities = self._get_representations(
            project_name, all_repre_ids
        )
        for repre_entity in repre_entities:
            version_id = repre_entity["versionId"]
            version_entity = version_entities_by_id[version_id]
            product_id = version_entity["productId"]
            product_entity = product_entities_by_id[product_id]
            folder_id = product_entity["folderId"]
            folder_entity = folder_entities_by_id[folder_id]

            repre_context_by_id[repre_entity["id"]] = {
                "project": project_entity,
                "folder": folder_entity,
                "product": product_entity,
                "version": version_entity,
                "representation": repre_entity,
            }

        return version_context_by_id, repre_context_by_id

    def _contexts_for_representations(self, project_name, repre_ids):
        """Get contexts for given representation ids.

        Prepare version contexts for 'ProductLoaderPlugin' and representation
        contexts for 'LoaderPlugin' for all children representations of
        given versions.

        This method is very similar to '_contexts_for_versions' but the
        queries of entities are called in a different order.

        Args:
            project_name (str): Project name.
            repre_ids (Iterable[str]): Representation ids.

        Returns:
            tuple[list[dict[str, Any]], list[dict[str, Any]]]: Version and
                representation contexts.

        """
        version_context_by_id = {}
        repre_context_by_id = {}
        if not project_name and not repre_ids:
            return version_context_by_id, repre_context_by_id

        self._cache_representations_hierarchy(project_name, repre_ids)
        repre_entities = self._get_representations(
            project_name, repre_ids
        )
        version_ids = {r["versionId"] for r in repre_entities}
        version_entities = self._get_versions(
            project_name, version_ids
        )
        version_entities_by_id = {
            v["id"]: v for v in version_entities
        }

        product_ids = {v["productId"] for v in version_entities_by_id.values()}
        product_entities = self._get_products(
            project_name, product_ids

        )
        product_entities_by_id = {
            p["id"]: p for p in product_entities
        }

        folder_ids = {p["folderId"] for p in product_entities_by_id.values()}
        folder_entities = self._get_folders(
            project_name, folder_ids
        )
        folder_entities_by_id = {
            f["id"]: f for f in folder_entities
        }

        project_entity = self._get_project(project_name)

        version_context_by_id = {}
        for version_id, version_entity in version_entities_by_id.items():
            product_id = version_entity["productId"]
            product_entity = product_entities_by_id[product_id]
            folder_id = product_entity["folderId"]
            folder_entity = folder_entities_by_id[folder_id]
            version_context_by_id[version_id] = {
                "project": project_entity,
                "folder": folder_entity,
                "product": product_entity,
                "version": version_entity,
            }

        for repre_entity in repre_entities:
            version_id = repre_entity["versionId"]
            version_entity = version_entities_by_id[version_id]
            product_id = version_entity["productId"]
            product_entity = product_entities_by_id[product_id]
            folder_id = product_entity["folderId"]
            folder_entity = folder_entities_by_id[folder_id]

            repre_context_by_id[repre_entity["id"]] = {
                "project": project_entity,
                "folder": folder_entity,
                "product": product_entity,
                "version": version_entity,
                "representation": repre_entity,
            }
        return version_context_by_id, repre_context_by_id

    def _get_project(self, project_name: str) -> dict[str, Any]:
        cache = self._projects_cache[project_name]
        if not cache.is_valid:
            cache.update_data(ayon_api.get_project(project_name))
        return cache.get_data()

    def _get_folders(
        self, project_name: str, folder_ids: set[str]
    ) -> list[dict[str, Any]]:
        """Get folders by ids."""
        return self._get_entities(
            project_name,
            folder_ids,
            self._folders_cache,
            ayon_api.get_folders,
            "folder_ids",
        )

    def _get_tasks(
        self, project_name: str, task_ids: set[str]
    ) -> list[dict[str, Any]]:
        """Get tasks by ids."""
        return self._get_entities(
            project_name,
            task_ids,
            self._tasks_cache,
            ayon_api.get_tasks,
            "task_ids",
        )

    def _get_products(
        self, project_name: str, product_ids: set[str]
    ) -> list[dict[str, Any]]:
        """Get products by ids."""
        return self._get_entities(
            project_name,
            product_ids,
            self._products_cache,
            ayon_api.get_products,
            "product_ids",
        )

    def _get_versions(
        self, project_name: str, version_ids: set[str]
    ) -> list[dict[str, Any]]:
        """Get versions by ids."""
        return self._get_entities(
            project_name,
            version_ids,
            self._versions_cache,
            ayon_api.get_versions,
            "version_ids",
        )

    def _get_representations(
        self, project_name: str, representation_ids: set[str]
    ) -> list[dict[str, Any]]:
        """Get representations by ids."""
        return self._get_entities(
            project_name,
            representation_ids,
            self._representations_cache,
            ayon_api.get_representations,
            "representation_ids",
        )

    def _get_repre_ids_by_version_ids(
        self, project_name: str, version_ids: set[str]
    ) -> dict[str, set[str]]:
        output = {}
        if not version_ids:
            return output

        project_cache = self._repre_parents_cache[project_name]
        missing_ids = set()
        for version_id in version_ids:
            cache = project_cache[version_id]
            if cache.is_valid:
                output[version_id] = cache.get_data()
            else:
                missing_ids.add(version_id)

        if missing_ids:
            # Pre-fill so versions without representations are cached too
            #   and don't trigger a server query on every context menu
            repre_ids_by_version_id = {
                version_id: set()
                for version_id in missing_ids
            }
            # Only ids are needed, full entities are fetched with
            #   their parents in '_cache_representations_hierarchy'
            for repre in ayon_api.get_representations(
                project_name,
                version_ids=missing_ids,
                fields={"id", "versionId"},
            ):
                repre_ids_by_version_id[repre["versionId"]].add(repre["id"])

            for version_id, repre_ids in repre_ids_by_version_id.items():
                output[version_id] = repre_ids
                project_cache[version_id].update_data(set(repre_ids))

        return output

    def _cache_representations_hierarchy(
        self, project_name: str, repre_ids: set[str]
    ) -> None:
        """Cache representations with their parents using a single query.

        Fetches representation, version, product and folder entities in one
        request instead of one request per entity type.

        Args:
            project_name (str): Project name.
            repre_ids (set[str]): Representation ids.

        """
        repre_cache = self._representations_cache[project_name]
        missing_ids = {
            repre_id
            for repre_id in repre_ids
            if not repre_cache[repre_id].is_valid
        }
        if not missing_ids:
            return

        hierarchy_by_repre_id = ayon_api.get_representations_hierarchy(
            project_name,
            missing_ids,
            project_fields=set(),
            task_fields=set(),
        )
        for hierarchy in hierarchy_by_repre_id.values():
            if hierarchy.representation is None:
                continue
            for cache, entity in (
                (repre_cache, hierarchy.representation),
                (self._versions_cache[project_name], hierarchy.version),
                (self._products_cache[project_name], hierarchy.product),
                (self._folders_cache[project_name], hierarchy.folder),
            ):
                cache[entity["id"]].update_data(entity)

    def _get_entities(
        self,
        project_name: str,
        entity_ids: set[str],
        cache: NestedCacheItem,
        getter: Callable,
        filter_arg: str,
    ) -> list[dict[str, Any]]:
        entities = []
        if not entity_ids:
            return entities

        missing_ids = set()
        project_cache = cache[project_name]
        for entity_id in entity_ids:
            entity_cache = project_cache[entity_id]
            if entity_cache.is_valid:
                entities.append(entity_cache.get_data())
            else:
                missing_ids.add(entity_id)

        if missing_ids:
            for entity in getter(project_name, **{filter_arg: missing_ids}):
                entities.append(entity)
                entity_id = entity["id"]
                project_cache[entity_id].update_data(entity)
        return entities

    def _get_action_items_for_contexts(
        self,
        project_name,
        version_context_by_id,
        repre_context_by_id,
        loaders_grouping,
    ):
        """Prepare action items based on contexts.

        Actions are prepared based on discovered loader plugins and contexts.
        The context must be valid for the loader plugin.

        Args:
            project_name (str): Project name.
            version_context_by_id (dict[str, dict[str, Any]]): Version
                contexts by version id.
            repre_context_by_id (dict[str, dict[str, Any]]): Representation
            loaders_grouping (LoadersGrouping): Whether the items of a
                representation loader are grouped under the loader label.
        """

        action_items = []
        if not version_context_by_id and not repre_context_by_id:
            return action_items

        product_loaders, repre_loaders = self._get_loaders(project_name)

        repre_contexts_by_name = collections.defaultdict(list)
        for repre_context in repre_context_by_id.values():
            repre_name = repre_context["representation"]["name"]
            repre_contexts_by_name[repre_name].append(repre_context)

        for loader in repre_loaders:
            loader_repres = []
            for repre_name, repre_contexts in repre_contexts_by_name.items():
                filtered_repre_contexts = filter_repre_contexts_by_loader(
                    repre_contexts, loader)
                if not filtered_repre_contexts:
                    continue

                repre_ids = {
                    repre_context["representation"]["id"]
                    for repre_context in filtered_repre_contexts
                }
                loader_repres.append((repre_name, repre_contexts, repre_ids))

            group_by_loader = (
                loaders_grouping is LoadersGrouping.GROUPED
                or (
                    loaders_grouping is LoadersGrouping.GROUPED_IF_MULTIPLE
                    and len(loader_repres) > 1
                )
            )
            for repre_name, repre_contexts, repre_ids in loader_repres:
                item = self._create_loader_action_item(
                    loader,
                    repre_contexts,
                    repre_ids,
                    "representation",
                    group_by_loader=group_by_loader,
                    repre_name=repre_name,
                )
                action_items.append(item)

        # Product Loaders.
        product_folder_ids = set()
        product_ids = set()
        for product_context in version_context_by_id.values():
            product_ids.add(product_context["product"]["id"])
            product_folder_ids.add(product_context["folder"]["id"])

        version_ids = set(version_context_by_id.keys())
        version_contexts = list(version_context_by_id.values())
        for loader in product_loaders:
            item = self._create_loader_action_item(
                loader,
                version_contexts,
                version_ids,
                "version",
                # A loader of whole versions has no representations to list
                group_by_loader=False,
            )
            action_items.append(item)
        return action_items

    def _get_loader_action_items(
        self,
        project_name: str,
        entity_ids: set[str],
        entity_type: str,
        version_context_by_id: dict[str, dict[str, Any]],
        repre_context_by_id: dict[str, dict[str, Any]],
    ) -> list[ActionItem]:
        """

        Args:
            project_name (str): Project name.
            entity_ids (set[str]): Selected entity ids.
            entity_type (str): Selected entity type.
            version_context_by_id (dict[str, dict[str, Any]]): Version context
                by id.
            repre_context_by_id (dict[str, dict[str, Any]]): Representation
                context by id.

        Returns:
            list[ActionItem]: List of action items.

        """
        entities_cache = self._prepare_entities_cache(
            project_name,
            entity_type,
            version_context_by_id,
            repre_context_by_id,
        )
        selection = LoaderActionSelection(
            project_name,
            entity_ids,
            entity_type,
            entities_cache=entities_cache
        )
        items = []
        for action in self._loader_actions.get_action_items(selection):
            items.append(ActionItem(
                action.identifier,
                label=action.label,
                group_label=action.group_label,
                icon=action.icon,
                tooltip=None,  # action.tooltip,
                order=action.order,
                data=action.data,
                options=None,
                alternative_launch_items=[
                    ActionAlternativeItem(
                        identifier=item.identifier,
                        icon=item.icon,
                        tooltip=item.tooltip,
                    )
                    for item in action.alternative_launch_items
                ],
            ))
        return items

    def _prepare_entities_cache(
        self,
        project_name: str,
        entity_type: str,
        version_context_by_id: dict[str, dict[str, Any]],
        repre_context_by_id: dict[str, dict[str, Any]],
    ):
        project_entity = None
        folders_by_id = {}
        products_by_id = {}
        versions_by_id = {}
        representations_by_id = {}
        for context in version_context_by_id.values():
            if project_entity is None:
                project_entity = context["project"]
            folder_entity = context["folder"]
            product_entity = context["product"]
            version_entity = context["version"]
            folders_by_id[folder_entity["id"]] = folder_entity
            products_by_id[product_entity["id"]] = product_entity
            versions_by_id[version_entity["id"]] = version_entity

        for context in repre_context_by_id.values():
            repre_entity = context["representation"]
            representations_by_id[repre_entity["id"]] = repre_entity

        # Mapping has to be for all child entities which is available for
        #   representations only if version is selected
        representation_ids_by_version_id = {}
        if entity_type == "version":
            representation_ids_by_version_id = {
                version_id: set()
                for version_id in versions_by_id
            }
            for context in repre_context_by_id.values():
                repre_entity = context["representation"]
                v_id = repre_entity["versionId"]
                representation_ids_by_version_id[v_id].add(repre_entity["id"])

        return SelectionEntitiesCache(
            project_name,
            project_entity=project_entity,
            folders_by_id=folders_by_id,
            products_by_id=products_by_id,
            versions_by_id=versions_by_id,
            representations_by_id=representations_by_id,
            representation_ids_by_version_id=representation_ids_by_version_id,
        )

    def _trigger_version_loader(
        self,
        loader,
        options,
        project_name,
        version_ids,
    ):
        """Trigger version loader.

        This triggers 'load' method of 'ProductLoaderPlugin' for given version
        ids.

        Note:
            Even when the plugin is 'ProductLoaderPlugin' it actually expects
                versions and should be named 'VersionLoaderPlugin'. Because it
                is planned to refactor load system and introduce
                'LoaderAction' plugins it is not relevant to change it
                anymore.

        Args:
            loader (ProductLoaderPlugin): Loader plugin to use.
            options (dict): Option values for loader.
            project_name (str): Project name.
            version_ids (Iterable[str]): Version ids.
        """

        project_entity = ayon_api.get_project(project_name)

        version_entities = list(ayon_api.get_versions(
            project_name, version_ids=version_ids
        ))
        product_ids = {v["productId"] for v in version_entities}
        product_entities = self._get_products(
            project_name, product_ids
        )
        product_entities_by_id = {p["id"]: p for p in product_entities}
        folder_ids = {p["folderId"] for p in product_entities_by_id.values()}
        folder_entities = self._get_folders(
            project_name, folder_ids=folder_ids
        )
        folder_entities_by_id = {f["id"]: f for f in folder_entities}
        product_contexts = []
        for version_entity in version_entities:
            product_id = version_entity["productId"]
            product_entity = product_entities_by_id[product_id]
            folder_id = product_entity["folderId"]
            folder_entity = folder_entities_by_id[folder_id]
            product_contexts.append({
                "project": project_entity,
                "folder": folder_entity,
                "product": product_entity,
                "version": version_entity,
            })

        return self._load_products_by_loader(
            loader, product_contexts, options
        )

    def _trigger_representation_loader(
        self,
        loader,
        options,
        project_name,
        representation_ids,
    ):
        """Trigger representation loader.

        This triggers 'load' method of 'LoaderPlugin' for given representation
            ids. For that are prepared contexts for each representation, with
            all parent entities.

        Args:
            loader (LoaderPlugin): Loader plugin to use.
            options (dict): Option values for loader.
            project_name (str): Project name.
            representation_ids (Iterable[str]): Representation ids.
        """

        project_entity = ayon_api.get_project(project_name)
        repre_entities = list(ayon_api.get_representations(
            project_name, representation_ids=representation_ids
        ))
        version_ids = {r["versionId"] for r in repre_entities}
        version_entities = ayon_api.get_versions(
            project_name, version_ids=version_ids
        )
        version_entities_by_id = {v["id"]: v for v in version_entities}
        product_ids = {
            v["productId"] for v in version_entities_by_id.values()
        }
        product_entities = ayon_api.get_products(
            project_name, product_ids=product_ids
        )
        product_entities_by_id = {p["id"]: p for p in product_entities}
        folder_ids = {p["folderId"] for p in product_entities_by_id.values()}
        folder_entities = ayon_api.get_folders(
            project_name, folder_ids=folder_ids
        )
        folder_entities_by_id = {f["id"]: f for f in folder_entities}
        repre_contexts = []
        for repre_entity in repre_entities:
            version_id = repre_entity["versionId"]
            version_entity = version_entities_by_id[version_id]
            product_id = version_entity["productId"]
            product_entity = product_entities_by_id[product_id]
            folder_id = product_entity["folderId"]
            folder_entity = folder_entities_by_id[folder_id]
            repre_contexts.append({
                "project": project_entity,
                "folder": folder_entity,
                "product": product_entity,
                "version": version_entity,
                "representation": repre_entity,
            })

        return self._load_representations_by_loader(
            loader, repre_contexts, options
        )

    def _load_representations_by_loader(
        self,
        loader,
        repre_contexts,
        options
    ):
        """Loops through list of repre_contexts and loads them with one loader

        Args:
            loader (LoaderPlugin): Loader plugin to use.
            repre_contexts (list[dict]): Full info about selected
                representations, containing repre, version, product, folder
                and project entities.
            options (dict): Data from options.
        """

        error_info = []
        for repre_context in repre_contexts:
            version_entity = repre_context["version"]
            version = version_entity["version"]
            if version < 0:
                version = "Hero"
            try:
                load_with_repre_context(
                    loader,
                    repre_context,
                    options=options
                )

            except IncompatibleLoaderError as exc:
                self._log.warning("%s", exc)
                error_info.append((
                    "Incompatible Loader",
                    None,
                    repre_context["representation"]["name"],
                    repre_context["product"]["name"],
                    version
                ))

            except Exception as exc:
                error_info.append((
                    str(exc),
                    _format_traceback_if_needed(exc),
                    repre_context["representation"]["name"],
                    repre_context["product"]["name"],
                    version
                ))
        return error_info

    def _load_products_by_loader(
        self,
        loader,
        version_contexts,
        options
    ):
        """Triggers load with ProductLoader type of loaders.

        Warning:
            Plugin is named 'ProductLoader' but version is passed to context
                too.

        Args:
            loader (ProductLoader): Loader used to load.
            version_contexts (list[dict[str, Any]]): For context for each
                version.
            options (dict[str, Any]): Options for loader that user could fill.
        """

        error_info = []
        if loader.is_multiple_contexts_compatible:
            product_names = []
            for context in version_contexts:
                product_name = context.get("product", {}).get("name") or "N/A"
                product_names.append(product_name)
            try:
                load_with_product_contexts(
                    loader,
                    version_contexts,
                    options=options
                )
            except Exception as exc:
                error_info.append((
                    str(exc),
                    _format_traceback_if_needed(exc),
                    None,
                    ", ".join(product_names),
                    None
                ))
        else:
            for version_context in version_contexts:
                product_name = (
                    version_context.get("product", {}).get("name") or "N/A"
                )
                try:
                    load_with_product_context(
                        loader,
                        version_context,
                        options=options
                    )

                except Exception as exc:
                    error_info.append((
                        str(exc),
                        _format_traceback_if_needed(exc),
                        None,
                        product_name,
                        None
                    ))

        return error_info
