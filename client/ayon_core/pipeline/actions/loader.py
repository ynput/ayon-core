"""API for actions for loader tool.

Even though the api is meant for the loader tool, the api should be possible
    to use in a standalone way out of the loader tool.

To use add actions, make sure your addon does inherit from
    'IPluginPaths' and implements 'get_loader_action_plugin_paths' which
    returns paths to python files with loader actions.

The plugin is used to collect available actions for the given context and to
    execute them. Selection is defined with 'LoaderActionSelection' object
    that also contains a cache of entities and project anatomy.

Implementing 'get_action_items' allows the plugin to define what actions
    are shown and available for the selection. Because for a single selection
    can be shown multiple actions with the same action identifier, the action
    items also have 'data' attribute which can be used to store additional
    data for the action (they have to be json-serializable).

The action is triggered by calling the 'execute_action' method. Which takes
    the action identifier, the selection, the additional data from the action
    item, form values from the form if any and 'LoaderActionTriggerInfo'
    with information about how the action was triggered.

Action item can define 'alternative_launch_items' which allow the user to
    launch the action in alternative ways. Each alternative launch has its
    own identifier, icon and tooltip and is shown as a button next to
    the action in the menu. Identifier of the alternative launch is passed
    to 'execute_action' of the plugin in 'trigger_info' as
    'alternative_identifier'. What an alternative launch does is fully up
    to the plugin, it can e.g. return a form with options first, ask for
    confirmation or do something completely different. Plugins implementing
    'execute_action' without 'trigger_info' argument are still supported.

Using 'LoaderActionResult' as the output of 'execute_action' can trigger to
    show a message in UI or to show an additional form ('ActionForm')
    which would retrigger the action with the values from the form on
    submitting. That allows handling of multistep actions.

It is also recommended that the plugin does override the 'identifier'
    attribute. The identifier has to be unique across all plugins.
    Class name is used by default.

The selection wrapper currently supports the following types of entity types:
    - version
    - representation
It is planned to add 'folder' and 'task' selection in the future.

NOTE: It is possible to trigger 'execute_action' without ever calling
    'get_action_items', that can be handy in automations.

The whole logic is wrapped into 'LoaderActionsContext'. It takes care of
    the discovery of plugins and wraps the collection and execution of
    action items. Method 'execute_action' on context also requires plugin
    identifier.

The flow of the logic is (in the loader tool):
    1. User selects entities in the UI.
    2. Right-click the selected entities.
    3. Use 'LoaderActionsContext' to collect items using 'get_action_items'.
    4. Show a menu (with submenus) in the UI.
    5. If a user selects an action, the action is triggered using
        'execute_action' on the context. If the user clicked a button of
        an alternative launch, identifier of the alternative launch is
        passed in 'trigger_info' as 'alternative_identifier'.
    5a. If the action returns 'LoaderActionResult', show a 'message' if it is
        filled and show a form dialog if 'form' is filled.
    5b. If the user submitted the form, trigger the action again with the
        values from the form (and the same 'trigger_info') and repeat
        from 5a.

"""
from __future__ import annotations

from abc import ABC, abstractmethod
import collections
import copy
from dataclasses import dataclass, field
import logging
import os
import typing
from typing import Optional, Any, Callable

import ayon_api

from ayon_core import AYON_CORE_ROOT
from ayon_core.lib import StrEnum, Logger, is_func_signature_supported
from ayon_core.lib.icon_definitions import IconBase, MaterialSymbolsIcon
from ayon_core.host import AbstractHost
from ayon_core.addon import AddonsManager, IPluginPaths
from ayon_core.settings import get_studio_settings, get_project_settings
from ayon_core.pipeline import Anatomy
from ayon_core.pipeline.plugin_discover import discover_plugins

from .structures import ActionClipboard, ActionForm

if typing.TYPE_CHECKING:
    from typing import Union

    from ayon_core.lib import AbstractAttrDef

    DataBaseType = Union[str, int, float, bool]
    DataType = dict[str, Union[DataBaseType, list[DataBaseType]]]

_PLACEHOLDER = object()


class LoaderSelectedType(StrEnum):
    """Selected entity type."""
    # folder = "folder"
    # task = "task"
    version = "version"
    representation = "representation"


class SelectionEntitiesCache:
    """Cache of entities used as helper in the selection wrapper.

    It is possible to get entities based on ids with helper methods to get
        entities, their parents or their children's entities.

    The goal is to avoid multiple API calls for the same entity in multiple
        action plugins.

    The cache is based on the selected project. Entities are fetched
        if are not in cache yet.
    """
    def __init__(
        self,
        project_name: str,
        project_entity: Optional[dict[str, Any]] = None,
        folders_by_id: Optional[dict[str, dict[str, Any]]] = None,
        tasks_by_id: Optional[dict[str, dict[str, Any]]] = None,
        products_by_id: Optional[dict[str, dict[str, Any]]] = None,
        versions_by_id: Optional[dict[str, dict[str, Any]]] = None,
        representations_by_id: Optional[dict[str, dict[str, Any]]] = None,
        task_ids_by_folder_id: Optional[dict[str, set[str]]] = None,
        product_ids_by_folder_id: Optional[dict[str, set[str]]] = None,
        version_ids_by_product_id: Optional[dict[str, set[str]]] = None,
        representation_ids_by_version_id: Optional[dict[str, set[str]]] = None,
    ):
        self._project_name = project_name
        self._project_entity = project_entity
        self._folders_by_id = folders_by_id or {}
        self._tasks_by_id = tasks_by_id or {}
        self._products_by_id = products_by_id or {}
        self._versions_by_id = versions_by_id or {}
        self._representations_by_id = representations_by_id or {}

        self._task_ids_by_folder_id = task_ids_by_folder_id or {}
        self._product_ids_by_folder_id = product_ids_by_folder_id or {}
        self._version_ids_by_product_id = version_ids_by_product_id or {}
        self._representation_ids_by_version_id = (
            representation_ids_by_version_id or {}
        )

    def get_project(self) -> dict[str, Any]:
        """Get project entity"""
        if self._project_entity is None:
            self._project_entity = ayon_api.get_project(self._project_name)
        return copy.deepcopy(self._project_entity)

    def get_folders(
        self, folder_ids: set[str]
    ) -> list[dict[str, Any]]:
        return self._get_entities(
            folder_ids,
            self._folders_by_id,
            "folder_ids",
            ayon_api.get_folders,
        )

    def get_tasks(
        self, task_ids: set[str]
    ) -> list[dict[str, Any]]:
        return self._get_entities(
            task_ids,
            self._tasks_by_id,
            "task_ids",
            ayon_api.get_tasks,
        )

    def get_products(
        self, product_ids: set[str]
    ) -> list[dict[str, Any]]:
        return self._get_entities(
            product_ids,
            self._products_by_id,
            "product_ids",
            ayon_api.get_products,
        )

    def get_versions(
        self, version_ids: set[str]
    ) -> list[dict[str, Any]]:
        return self._get_entities(
            version_ids,
            self._versions_by_id,
            "version_ids",
            ayon_api.get_versions,
        )

    def get_representations(
        self, representation_ids: set[str]
    ) -> list[dict[str, Any]]:
        return self._get_entities(
            representation_ids,
            self._representations_by_id,
            "representation_ids",
            ayon_api.get_representations,
        )

    def get_folders_tasks(
        self, folder_ids: set[str]
    ) -> list[dict[str, Any]]:
        task_ids = self._fill_parent_children_ids(
            folder_ids,
            "folderId",
            "folder_ids",
            self._task_ids_by_folder_id,
            ayon_api.get_tasks,
        )
        return self.get_tasks(task_ids)

    def get_folders_products(
        self, folder_ids: set[str]
    ) -> list[dict[str, Any]]:
        product_ids = self._get_folders_products_ids(folder_ids)
        return self.get_products(product_ids)

    def get_tasks_versions(
        self, task_ids: set[str]
    ) -> list[dict[str, Any]]:
        folder_ids = {
            task["folderId"]
            for task in self.get_tasks(task_ids)
        }
        product_ids = self._get_folders_products_ids(folder_ids)
        output = []
        for version in self.get_products_versions(product_ids):
            task_id = version["taskId"]
            if task_id in task_ids:
                output.append(version)
        return output

    def get_products_versions(
        self, product_ids: set[str]
    ) -> list[dict[str, Any]]:
        version_ids = self._fill_parent_children_ids(
            product_ids,
            "productId",
            "product_ids",
            self._version_ids_by_product_id,
            ayon_api.get_versions,
        )
        return self.get_versions(version_ids)

    def get_versions_representations(
        self, version_ids: set[str]
    ) -> list[dict[str, Any]]:
        repre_ids = self._fill_parent_children_ids(
            version_ids,
            "versionId",
            "version_ids",
            self._representation_ids_by_version_id,
            ayon_api.get_representations,
        )
        return self.get_representations(repre_ids)

    def get_tasks_folders(self, task_ids: set[str]) -> list[dict[str, Any]]:
        folder_ids = {
            task["folderId"]
            for task in self.get_tasks(task_ids)
        }
        return self.get_folders(folder_ids)

    def get_products_folders(
        self, product_ids: set[str]
    ) -> list[dict[str, Any]]:
        folder_ids = {
            product["folderId"]
            for product in self.get_products(product_ids)
        }
        return self.get_folders(folder_ids)

    def get_versions_products(
        self, version_ids: set[str]
    ) -> list[dict[str, Any]]:
        product_ids = {
            version["productId"]
            for version in self.get_versions(version_ids)
        }
        return self.get_products(product_ids)

    def get_versions_tasks(
        self, version_ids: set[str]
    ) -> list[dict[str, Any]]:
        task_ids = {
            version["taskId"]
            for version in self.get_versions(version_ids)
            if version["taskId"]
        }
        return self.get_tasks(task_ids)

    def get_representations_versions(
        self, representation_ids: set[str]
    ) -> list[dict[str, Any]]:
        version_ids = {
            repre["versionId"]
            for repre in self.get_representations(representation_ids)
        }
        return self.get_versions(version_ids)

    def _get_folders_products_ids(self, folder_ids: set[str]) -> set[str]:
        return self._fill_parent_children_ids(
            folder_ids,
            "folderId",
            "folder_ids",
            self._product_ids_by_folder_id,
            ayon_api.get_products,
        )

    def _fill_parent_children_ids(
        self,
        entity_ids: set[str],
        parent_key: str,
        filter_attr: str,
        parent_mapping: dict[str, set[str]],
        getter: Callable,
    ) -> set[str]:
        if not entity_ids:
            return set()
        children_ids = set()
        missing_ids = set()
        for entity_id in entity_ids:
            _children_ids = parent_mapping.get(entity_id)
            if _children_ids is None:
                missing_ids.add(entity_id)
            else:
                children_ids.update(_children_ids)
        if missing_ids:
            entities_by_parent_id = collections.defaultdict(set)
            for entity in getter(
                self._project_name,
                fields={"id", parent_key},
                **{filter_attr: missing_ids},
            ):
                child_id = entity["id"]
                children_ids.add(child_id)
                entities_by_parent_id[entity[parent_key]].add(child_id)

            for entity_id in missing_ids:
                parent_mapping[entity_id] = entities_by_parent_id[entity_id]

        return children_ids

    def _get_entities(
        self,
        entity_ids: set[str],
        cache_var: dict[str, Any],
        filter_arg: str,
        getter: Callable,
    ) -> list[dict[str, Any]]:
        if not entity_ids:
            return []

        output = []
        missing_ids: set[str] = set()
        for entity_id in entity_ids:
            entity = cache_var.get(entity_id)
            if entity_id not in cache_var:
                missing_ids.add(entity_id)
                cache_var[entity_id] = None
            elif entity:
                output.append(entity)

        if missing_ids:
            for entity in getter(
                self._project_name,
                **{filter_arg: missing_ids}
            ):
                output.append(entity)
                cache_var[entity["id"]] = entity
        return output


class LoaderActionSelection:
    """Selection of entities for loader actions.

    Selection tells action plugins what exactly is selected in the tool and
        which ids.

    Contains entity cache which can be used to get entities by their ids. Or
        to get project settings and anatomy.

    """
    def __init__(
        self,
        project_name: str,
        selected_ids: set[str],
        selected_type: LoaderSelectedType,
        *,
        project_anatomy: Optional[Anatomy] = None,
        project_settings: Optional[dict[str, Any]] = None,
        entities_cache: Optional[SelectionEntitiesCache] = None,
    ):
        self._project_name = project_name
        self._selected_ids = selected_ids
        self._selected_type = selected_type

        self._project_anatomy = project_anatomy
        self._project_settings = project_settings

        if entities_cache is None:
            entities_cache = SelectionEntitiesCache(project_name)
        self._entities_cache = entities_cache

    def get_entities_cache(self) -> SelectionEntitiesCache:
        return self._entities_cache

    def get_project_name(self) -> str:
        return self._project_name

    def get_selected_ids(self) -> set[str]:
        return set(self._selected_ids)

    def get_selected_type(self) -> str:
        return self._selected_type

    def get_project_settings(self) -> dict[str, Any]:
        if self._project_settings is None:
            self._project_settings = get_project_settings(self._project_name)
        return copy.deepcopy(self._project_settings)

    def get_project_anatomy(self) -> Anatomy:
        if self._project_anatomy is None:
            self._project_anatomy = Anatomy(
                self._project_name,
                project_entity=self.get_entities_cache().get_project(),
            )
        return self._project_anatomy

    project_name = property(get_project_name)
    selected_ids = property(get_selected_ids)
    selected_type = property(get_selected_type)
    project_settings = property(get_project_settings)
    project_anatomy = property(get_project_anatomy)
    entities = property(get_entities_cache)

    # --- Helper methods ---
    def versions_selected(self) -> bool:
        """Selected entity type is version.

        Returns:
            bool: True if selected entity type is version.

        """
        return self._selected_type == LoaderSelectedType.version

    def representations_selected(self) -> bool:
        """Selected entity type is representation.

        Returns:
            bool: True if selected entity type is representation.

        """
        return self._selected_type == LoaderSelectedType.representation

    def get_selected_version_entities(self) -> list[dict[str, Any]]:
        """Retrieve selected version entities.

        An empty list is returned if 'version' is not the selected
            entity type.

        Returns:
            list[dict[str, Any]]: List of selected version entities.

        """
        if self.versions_selected():
            return self.entities.get_versions(self.selected_ids)
        return []

    def get_selected_representation_entities(self) -> list[dict[str, Any]]:
        """Retrieve selected representation entities.

        An empty list is returned if 'representation' is not the selected
            entity type.

        Returns:
            list[dict[str, Any]]: List of selected representation entities.

        """
        if self.representations_selected():
            return self.entities.get_representations(self.selected_ids)
        return []


def _default_alt_icon():
    return MaterialSymbolsIcon("check_box_outline_blank")


@dataclass
class LoaderActionAlternativeItem:
    """Alternative way how to launch a loader action.

    Is shown as a button next to the action item in UI.

    Attributes:
        identifier (str): Identifier of the alternative launch. Is passed
            to 'execute_action' of the plugin in 'trigger_info' as
            'alternative_identifier'.
            Has to be unique for the action item.
        icon (IconBase | dict[str, Any]): Icon definition. Default
            option box icon is used if not set.
        tooltip (str | None): Tooltip of the button.

    """
    identifier: str
    icon: IconBase | dict[str, Any] = field(default_factory=_default_alt_icon)
    tooltip: str | None = None


@dataclass(frozen=True)
class LoaderActionTriggerInfo:
    """Information about how a loader action was triggered.

    New attributes may be added in the future, all of them have
        a default value.

    Attributes:
        alternative_identifier (str | None): Identifier of alternative
            launch used to launch the action. 'None' if the action was
            launched the usual way.

    """
    alternative_identifier: str | None = None

    def to_data(self) -> dict[str, Any]:
        return {
            "alternative_identifier": self.alternative_identifier,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> LoaderActionTriggerInfo:
        return cls(**data)


@dataclass
class LoaderActionItem:
    """Item of loader action.

    Action plugins return these items as possible actions to run for a given
        context.

    Because the action item can be related to a specific entity
        and not the whole selection, they also have to define the entity type
        and ids to be executed on.

    Attributes:
        label (str): Text shown in UI.
        order (int): Order of the action in UI.
        group_label (str | None): Label of the group to which the action
            belongs.
        icon (IconBase | dict[str, Any] | None): Icon definition.
        data (DataType | None): Action item data.
        alternative_launch_items (list[LoaderActionAlternativeItem]):
            Alternative ways how to launch the action. UI shows a button
            for each of them next to the item.
        identifier (str): Identifier of the plugin which
            created the action item. Is filled automatically. Is not changed
            if is filled -> can lead to different plugin.

    """
    label: str
    order: int = 0
    group_label: str | None = None
    icon: IconBase | dict[str, Any] | None = None
    data: DataType | None = None
    alternative_launch_items: list[LoaderActionAlternativeItem] = field(
        default_factory=list
    )
    # Is filled automatically
    identifier: str = None


@dataclass
class LoaderActionResult:
    """Result of loader action execution.

    Attributes:
        message (str | None): Message to show in UI.
        success (bool): If the action was successful. Affects color of
            the message.
        form (Optional[ActionForm]): Form to show in UI.
        form_values (Optional[dict[str, Any]]): Values for the form. Can be
            used if the same form is re-shown e.g. because a user forgot to
            fill a required field.
        clipboard (Optional[ActionClipboard]): Content the tool puts to
            the clipboard.

    """
    message: str | None = None
    success: bool = True
    form: Optional[ActionForm] = None
    form_values: Optional[dict[str, Any]] = None
    clipboard: Optional[ActionClipboard] = None

    def to_json_data(self) -> dict[str, Any]:
        form = self.form
        if form is not None:
            form = form.to_json_data()
        clipboard = self.clipboard
        if clipboard is not None:
            clipboard = clipboard.to_json_data()
        return {
            "message": self.message,
            "success": self.success,
            "form": form,
            "form_values": self.form_values,
            "clipboard": clipboard,
        }

    @classmethod
    def from_json_data(cls, data: dict[str, Any]) -> "LoaderActionResult":
        data = dict(data)
        form = data.get("form")
        if form is not None:
            data["form"] = ActionForm.from_json_data(form)
        clipboard = data.get("clipboard")
        if clipboard is not None:
            data["clipboard"] = ActionClipboard.from_json_data(clipboard)
        return LoaderActionResult(**data)


class LoaderActionPlugin(ABC):
    """Plugin for loader actions.

    Plugin is responsible for getting action items and executing actions.

    """
    _log: Optional[logging.Logger] = None
    enabled: bool = True
    skip_discovery: bool = True

    def __init__(self, context: "LoaderActionsContext") -> None:
        self._context = context

    @property
    def log(self) -> logging.Logger:
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    @property
    def identifier(self) -> str:
        """Identifier of the plugin.

        Returns:
            str: Plugin identifier.

        """
        return self.__class__.__name__

    @property
    def host_name(self) -> str | None:
        """Name of the current host."""
        return self._context.get_host_name()

    @abstractmethod
    def get_action_items(
        self, selection: LoaderActionSelection
    ) -> list[LoaderActionItem]:
        """Action items for the selection.

        Args:
            selection (LoaderActionSelection): Selection.

        Returns:
            list[LoaderActionItem]: Action items.

        """
        pass

    @abstractmethod
    def execute_action(
        self,
        selection: LoaderActionSelection,
        data: Optional[DataType],
        form_values: dict[str, Any],
        trigger_info: LoaderActionTriggerInfo,
    ) -> Optional[LoaderActionResult]:
        """Execute an action.

        Notes:
            Implementations without 'trigger_info' argument are still
                supported, they are not able to know how the action
                was triggered.

        Args:
            selection (LoaderActionSelection): Selection wrapper. Can be used
                to get entities or get context of original selection.
            data (Optional[DataType]): Additional action item data.
            form_values (dict[str, Any]): Attribute values.
            trigger_info (LoaderActionTriggerInfo): Information about how
                the action was triggered.

        Returns:
            Optional[LoaderActionResult]: Result of the action execution.

        """
        pass


class LoaderActionsContext:
    """Wrapper for loader actions and their logic.

    Takes care about the public api of loader actions and internal logic like
        discovery and initialization of plugins.

    """
    def __init__(
        self,
        studio_settings: Optional[dict[str, Any]] = None,
        addons_manager: Optional[AddonsManager] = None,
        host: Optional[AbstractHost] = _PLACEHOLDER,
    ) -> None:
        self._log = Logger.get_logger(self.__class__.__name__)

        self._addons_manager = addons_manager
        self._host = host

        # Attributes that are re-cached on reset
        self._studio_settings = studio_settings
        self._plugins = None

    def reset(
        self, studio_settings: Optional[dict[str, Any]] = None
    ) -> None:
        """Reset context cache.

        Reset plugins and studio settings to reload them.

        Notes:
             Does not reset the cache of AddonsManger because there should not
                be a reason to do so.

        """
        self._studio_settings = studio_settings
        self._plugins = None

    def get_addons_manager(self) -> AddonsManager:
        if self._addons_manager is None:
            self._addons_manager = AddonsManager(
                settings=self.get_studio_settings()
            )
        return self._addons_manager

    def get_host(self) -> Optional[AbstractHost]:
        """Get current host integration.

        Returns:
            Optional[AbstractHost]: Host integration. Can be None if host
                integration is not registered -> probably not used in the
                host integration process.

        """
        if self._host is _PLACEHOLDER:
            from ayon_core.pipeline import registered_host

            self._host = registered_host()
        return self._host

    def get_host_name(self) -> str | None:
        host = self.get_host()
        if host is None:
            return None
        return host.name

    def get_studio_settings(self) -> dict[str, Any]:
        if self._studio_settings is None:
            self._studio_settings = get_studio_settings()
        return copy.deepcopy(self._studio_settings)

    def prepare_plugins(self) -> None:
        """Discover and initialize plugins if not done yet.

        Can be used to warm up the context before action items are needed.

        """
        self._get_plugins()

    def get_action_items(
        self, selection: LoaderActionSelection
    ) -> list[LoaderActionItem]:
        """Collect action items from all plugins for given selection.

        Args:
            selection (LoaderActionSelection): Selection wrapper.

        """
        output = []
        for plugin_id, plugin in self._get_plugins().items():
            try:
                for action_item in plugin.get_action_items(selection):
                    if action_item.identifier is None:
                        action_item.identifier = plugin_id
                    output.append(action_item)

            except Exception:
                self._log.warning(
                    "Failed to get action items for"
                    f" plugin '{plugin.identifier}'",
                    exc_info=True,
                )
        return output

    def execute_action(
        self,
        identifier: str,
        selection: LoaderActionSelection,
        data: Optional[DataType],
        form_values: dict[str, Any],
        trigger_info: LoaderActionTriggerInfo | None = None,
    ) -> Optional[LoaderActionResult]:
        """Trigger action execution.

        Args:
            identifier (str): Identifier of the plugin.
            selection (LoaderActionSelection): Selection wrapper. Can be used
                to get what is selected in UI and to get access to entity
                cache.
            data (Optional[DataType]): Additional action item data.
            form_values (dict[str, Any]): Form values related to action.
                Usually filled if action returned response with form.
            trigger_info (LoaderActionTriggerInfo | None): Information
                about how the action was triggered. Default trigger info
                is used if not passed.

        """
        if trigger_info is None:
            trigger_info = LoaderActionTriggerInfo()
        plugins_by_id = self._get_plugins()
        plugin = plugins_by_id[identifier]
        # Backwards compatibility for plugins without 'trigger_info' argument
        # TODO remove when all addons using the new signature are set as
        #   compatible with ayon core
        if is_func_signature_supported(
            plugin.execute_action,
            selection,
            data,
            form_values,
            trigger_info,
        ):
            return plugin.execute_action(
                selection,
                data,
                form_values,
                trigger_info,
            )
        return plugin.execute_action(selection, data, form_values)

    def _get_plugins(self) -> dict[str, LoaderActionPlugin]:
        if self._plugins is None:
            host_name = self.get_host_name()
            addons_manager = self.get_addons_manager()
            all_paths = [
                os.path.join(AYON_CORE_ROOT, "plugins", "loader")
            ]
            for addon in addons_manager.addons:
                if not isinstance(addon, IPluginPaths):
                    continue

                try:
                    if is_func_signature_supported(
                        addon.get_loader_action_plugin_paths,
                        host_name
                    ):
                        paths = addon.get_loader_action_plugin_paths(
                            host_name
                        )
                    else:
                        paths = addon.get_loader_action_plugin_paths()
                except Exception:
                    self._log.warning(
                        "Failed to get plugin paths for addon",
                        exc_info=True
                    )
                    continue

                if paths:
                    all_paths.extend(paths)

            result = discover_plugins(LoaderActionPlugin, all_paths)
            result.log_report()
            plugins = {}
            for cls in result.plugins:
                try:
                    plugin = cls(self)
                    if not plugin.enabled:
                        continue

                    plugin_id = plugin.identifier
                    if plugin_id in plugins:
                        self._log.warning(
                            "Duplicated plugins identifier found"
                            f" '{plugin_id}'."
                        )
                        continue

                    plugins[plugin_id] = plugin

                except Exception:
                    self._log.warning(
                        f"Failed to initialize plugin '{cls.__name__}'",
                        exc_info=True,
                    )
            self._plugins = plugins
        return self._plugins


class LoaderSimpleActionPlugin(LoaderActionPlugin):
    """Simple action plugin.

    This action will show exactly one action item defined by attributes
        on the class.

    Attributes:
        label: Label of the action item.
        order: Order of the action item.
        group_label: Label of the group to which the action belongs.
        icon: Icon definition shown next to label.
        alternative_launch_items: Alternative ways how to launch the action.
        options: Options of the action, their values are passed in
            'form_values'. An alternative launch showing the options form is
            added to the action item, default values of options are used
            when the action is launched the usual way.
        options_identifier: Identifier of the alternative launch showing
            the options form.

    """

    label: str | None = None
    order: int = 0
    group_label: str | None = None
    icon: IconBase | dict[str, Any] | None = None
    alternative_launch_items: list[LoaderActionAlternativeItem] | None = None
    # The values of options can be received from 'form_values'
    options: list[AbstractAttrDef] | None = None
    options_identifier: str = "options"
    skip_discovery: bool = True

    @abstractmethod
    def is_compatible(self, selection: LoaderActionSelection) -> bool:
        """Check if plugin is compatible with selection.

        Args:
            selection (LoaderActionSelection): Selection information.

        Returns:
            bool: True if plugin is compatible with selection.

        """
        pass

    @abstractmethod
    def execute_simple_action(
        self,
        selection: LoaderActionSelection,
        form_values: dict[str, Any],
        trigger_info: LoaderActionTriggerInfo,
    ) -> Optional[LoaderActionResult]:
        """Process action based on selection.

        Notes:
            Implementations without 'trigger_info' argument are still
                supported.

        Args:
            selection (LoaderActionSelection): Selection information.
            form_values (dict[str, Any]): Values from a form if there are any.
            trigger_info (LoaderActionTriggerInfo): Information about how
                the action was triggered.

        Returns:
            Optional[LoaderActionResult]: Result of the action.

        """
        pass

    def get_action_items(
        self, selection: LoaderActionSelection
    ) -> list[LoaderActionItem]:
        if self.is_compatible(selection):
            label = self.label or self.__class__.__name__
            alternative_launch_items = list(
                self.alternative_launch_items or []
            )
            if self.options:
                alternative_launch_items.append(
                    LoaderActionAlternativeItem(
                        self.options_identifier,
                        tooltip=f"{label} with options",
                    )
                )
            return [
                LoaderActionItem(
                    label=label,
                    order=self.order,
                    group_label=self.group_label,
                    icon=self.icon,
                    alternative_launch_items=alternative_launch_items,
                )
            ]
        return []

    def execute_action(
        self,
        selection: LoaderActionSelection,
        data: Optional[DataType],
        form_values: dict[str, Any],
        trigger_info: LoaderActionTriggerInfo,
    ) -> Optional[LoaderActionResult]:
        if not form_values and self.options:
            if trigger_info.alternative_identifier == self.options_identifier:
                label = self.label or self.__class__.__name__
                form = ActionForm(f"{label} Options", fields=self.options)
                return LoaderActionResult(form=form)

            # Auto-fill form values with defaults from options
            form_values = {
                attr.key: attr.default
                for attr in self.options
                if attr.is_value_def
            }

        # Backwards compatibility for plugins without 'trigger_info' argument
        # TODO remove when all addons using the new signature are set as
        #   compatible with ayon core
        if is_func_signature_supported(
            self.execute_simple_action,
            selection,
            form_values,
            trigger_info,
        ):
            return self.execute_simple_action(
                selection,
                form_values,
                trigger_info,
            )
        return self.execute_simple_action(selection, form_values)
