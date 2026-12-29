"""Workfile build mechanism using workfile templates.

Build templates are manually prepared using plugin definitions which create
placeholders inside the template which are populated on import.

This approach is very explicit to achieve very specific build logic that can be
targeted by task types and names.

Placeholders are created using placeholder plugins which should care about
logic and data of placeholder items. 'PlaceholderItem' is used to keep track
about its progress.
"""
from __future__ import annotations
import os
import re
import ast
import time
import threading
import collections
import copy
from abc import ABC, abstractmethod
from contextlib import contextmanager
from functools import wraps
from typing import Optional, Any, overload
from dataclasses import dataclass, field

import ayon_api
from ayon_api import (
    get_folders,
    get_folder_by_path,
    get_folder_links,
    get_task_by_name,
    get_products,
    get_last_versions,
    get_representations,
)

from ayon_core.settings import get_project_settings
from ayon_core.host import AbstractHost
from ayon_core.lib import (
    Logger,
    StringTemplate,
    filter_profiles,
    attribute_definitions,
)
from ayon_core.lib.events import EventSystem, EventCallback, Event
from ayon_core.pipeline.workfile import save_next_version
from ayon_core.pipeline.template_data import get_template_data
from ayon_core.pipeline.workfile.path_resolving import (
    get_workfile_template_key,
    get_workdir,
    get_last_workfile,
)

from ayon_core.lib.attribute_definitions import get_attributes_keys
from ayon_core.pipeline import Anatomy
from ayon_core.pipeline.load import (
    get_loaders_by_name,
    get_representation_contexts,
    load_with_repre_context,
)
from ayon_core.pipeline.plugin_discover import (
    discover,
    register_plugin,
    register_plugin_path,
    deregister_plugin,
    deregister_plugin_path
)

from ayon_core.pipeline.create import (
    CreateContext,
    HiddenCreator,
)

_NOT_SET = object()


class EntityResolutionError(Exception):
    """Exception raised when entity URI resolution fails."""


def resolve_entity_uri(entity_uri: str) -> str:
    """Resolve AYON entity URI to a filesystem path for local system."""
    response = ayon_api.post(
        "resolve",
        resolveRoots=True,
        uris=[entity_uri]
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Unable to resolve AYON entity URI filepath for "
            f"'{entity_uri}': {response.text}"
        )

    entities = response.data[0]["entities"]
    if len(entities) != 1:
        raise EntityResolutionError(
            f"Unable to resolve AYON entity URI '{entity_uri}' to a "
            f"single filepath. Received data: {response.data}"
        )
    return entities[0]["filePath"]


class TemplateNotFound(Exception):
    """Exception raised when template does not exist."""
    pass


class TemplateProfileNotFound(Exception):
    """Exception raised when current profile
    doesn't match any template profile"""
    pass


class TemplateAlreadyImported(Exception):
    """Error raised when Template was already imported by host for
    this session"""
    pass


class TemplateLoadFailed(Exception):
    """Error raised whend Template loader was unable to load the template"""
    pass


@dataclass
class TemplatePreset:
    """Dataclass for template preset information.

    Attributes:
        path (str): Resolved template filesystem path.
        keep_placeholder (bool): Whether placeholders should remain after
            processing.
        create_first_version (bool): Whether first workfile version should
            be created in workfile-creation flow.
        execute_on_app_launch (bool): Whether to execute template build on
            application launch.
        execute_on_new_file (bool): Whether to execute template build on
            new file creation.
        profile (dict): Defensive copy of the matched profile from project
            settings.
    """
    path: str | None = None
    keep_placeholder: bool = False
    create_first_version: bool = True
    execute_on_app_launch: bool = False
    execute_on_new_file: bool = False
    # For integration internal logic
    profile: dict[str, Any] | None = None

    def has_valid_path(self) -> bool:
        """Check if the template preset has valid path.

        Returns:
            bool: Preset has set path to an existing file.

        """
        return self.path and os.path.exists(self.path)


@dataclass
class PlaceholderPreviewItem:
    """Single entry of a placeholder preview."""
    label: str
    detail: Optional[str] = None

    def to_data(self) -> dict[str, Any]:
        return {"label": self.label, "detail": self.detail}

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> "PlaceholderPreviewItem":
        return cls(**data)


@dataclass
class PlaceholderPreview:
    """Preview of what a placeholder would do when populated."""
    title: str = ""
    items: list[PlaceholderPreviewItem] = field(default_factory=list)
    hint: Optional[str] = None
    is_error: bool = False
    hidden_items_count: int = 0

    def to_data(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "items": [item.to_data() for item in self.items],
            "hint": self.hint,
            "is_error": self.is_error,
            "hidden_items_count": self.hidden_items_count,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> "PlaceholderPreview":
        data = dict(data)
        data["items"] = [
            PlaceholderPreviewItem.from_data(item)
            for item in data.get("items") or []
        ]
        return cls(**data)


@dataclass
class PlaceholderPreset:
    """Pre-filled options for creating a placeholder."""

    label: str
    data: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    group: str = ""


class AbstractTemplateBuilder(ABC):
    """Abstraction of Template Builder.

    Builder cares about context, shared data, cache, discovery of plugins
    and trigger logic. Provides public api for host workfile build system.

    Rest of logic is based on plugins that care about collection and creation
    of placeholder items.

    Population of placeholders happens in loops. Each loop will collect all
    available placeholders, skip already populated, and populate the rest.

    Builder item has 2 types of shared data. Refresh lifetime which are cleared
    on refresh and populate lifetime which are cleared after loop of
    placeholder population.

    Args:
        host (Union[AbstractHost, ModuleType]): Implementation of host.
    """

    _log = None

    def __init__(self, host):
        # Get host name
        if isinstance(host, AbstractHost):
            host_name = host.name
        else:
            host_name = os.environ.get("AYON_HOST_NAME")

        self._host = host
        self._host_name = host_name

        # Shared data across placeholder plugins
        self._shared_data = {}
        self._shared_data_lock = threading.RLock()
        self._shared_populate_data = {}
        # When set, plugins see an empty scene-scan cache and rebuild it.
        #   The existing cache is replaced instead of cleared.
        self._shared_populate_cache_ignored = False

        # Where created objects of placeholder plugins will be stored
        self._placeholder_plugins = None
        self._loaders_by_name = None
        self._creators_by_name = None
        self._create_context = None

        self._project_settings = None

        self._current_folder_entity = _NOT_SET
        self._current_task_entity = _NOT_SET
        self._linked_folder_entities = _NOT_SET

        # Folder path and task name used instead of the host context
        self._context_override: Optional[tuple[str, Optional[str]]] = None

        # Errors collected during the last placeholder collection
        self._placeholder_errors = []

        # Link types of the project, used by load placeholder options
        self._link_types = None
        self._link_types_project = None

        self._event_system = EventSystem()

    @property
    def project_name(self):
        if isinstance(self._host, AbstractHost):
            return self._host.get_current_project_name()
        from ayon_core.pipeline import context_tools

        return context_tools.get_current_project_name()

    @property
    def current_folder_path(self):
        return self.get_current_context()["folder_path"]

    @property
    def current_task_name(self):
        return self.get_current_context()["task_name"]

    def get_selected_placeholder_identifiers(
        self,
    ) -> Optional[list[str]]:
        """Scene identifiers of placeholders selected in the host.

        Hosts can override this to let the tool follow the scene selection.
        Return ``None`` when the host does not expose a scene selection;
        return an empty list when nothing is selected.

        Returns:
            Optional[List[str]]: Selected scene identifiers, or None when
                selection syncing is not supported.

        """
        return None

    def get_current_context(self):
        if isinstance(self._host, AbstractHost):
            context = self._host.get_current_context()
        else:
            from ayon_core.pipeline import context_tools

            context = context_tools.get_current_context()
        if self._context_override is not None:
            folder_path, task_name = self._context_override
            context = {
                **context,
                "folder_path": folder_path,
                "task_name": task_name,
            }
        return context

    def set_context_override(
        self,
        folder_path: Optional[str] = None,
        task_name: Optional[str] = None,
    ) -> None:
        """Use a different folder and task than the host context.

        Placeholders are previewed and populated as if the scene was opened
        in the passed context, so a template can be tested with production
        data while it is opened in a different context. The host context
        itself is not changed.

        Args:
            folder_path (Optional[str]): Folder path used instead of the
                host context. The host context is used again when not
                passed.
            task_name (Optional[str]): Task name used with the folder path.

        """
        context_override = None
        if folder_path:
            context_override = (folder_path, task_name)
        if context_override == self._context_override:
            return

        self._context_override = context_override
        self._current_folder_entity = _NOT_SET
        self._current_task_entity = _NOT_SET
        self._linked_folder_entities = _NOT_SET
        # Shared data may be based on the context
        self.clear_shared_data()
        self.clear_shared_populate_data()

    def get_context_override(self) -> Optional[tuple[str, Optional[str]]]:
        """Folder path and task name used instead of the host context.

        Returns:
            Optional[tuple[str, Optional[str]]]: Folder path and task name,
                None when the host context is used.

        """
        return self._context_override

    @property
    def project_settings(self):
        if self._project_settings is None:
            self._project_settings = get_project_settings(self.project_name)
        return self._project_settings

    @property
    def current_folder_entity(self):
        if self._current_folder_entity is _NOT_SET:
            self._current_folder_entity = get_folder_by_path(
                self.project_name, self.current_folder_path
            )
        return self._current_folder_entity

    @property
    def current_task_entity(self):
        if self._current_task_entity is _NOT_SET:
            task_entity = None
            folder_entity = self.current_folder_entity
            # A folder-only context (e.g. a plate context) has no task name.
            #   Querying the server with None would fail in the GraphQL API.
            task_name = self.current_task_name
            if folder_entity and task_name:
                task_entity = get_task_by_name(
                    self.project_name,
                    folder_entity["id"],
                    task_name
                )
            self._current_task_entity = task_entity
        return self._current_task_entity

    @property
    def current_task_type(self):
        task_entity = self.current_task_entity
        if task_entity:
            return task_entity["taskType"]
        return None

    @property
    def create_context(self):
        if self._create_context is None:
            self._create_context = CreateContext(
                self.host,
                discover_publish_plugins=False,
                headless=True
            )
        return self._create_context

    def get_placeholder_plugin_classes(self):
        """Get placeholder plugin classes that can be used to build template.

        Default implementation looks for method
            'get_workfile_build_placeholder_plugins' on host.

        Returns:
            List[PlaceholderPlugin]: Plugin classes available for host.
        """
        plugins = []

        # Backwards compatibility
        if hasattr(self._host, "get_workfile_build_placeholder_plugins"):
            return [
                cls
                for cls in self._host.get_workfile_build_placeholder_plugins()
                if cls.__dict__.get("skip_discovery") is not True
            ]

        plugins.extend(discover(PlaceholderPlugin))
        return plugins

    @property
    def host(self):
        """Access to host implementation.

        Returns:
            Union[AbstractHost, ModuleType]: Implementation of host.
        """

        return self._host

    @property
    def host_name(self):
        """Name of 'host' implementation.

        Returns:
            str: Host's name.
        """

        return self._host_name

    @property
    def log(self):
        """Dynamically created logger for the plugin."""

        if self._log is None:
            self._log = Logger.get_logger(repr(self))
        return self._log

    def refresh(self):
        """Reset cached data."""

        self._placeholder_plugins = None
        self._loaders_by_name = None
        self._creators_by_name = None

        self._current_folder_entity = _NOT_SET
        self._current_task_entity = _NOT_SET
        self._linked_folder_entities = _NOT_SET

        self._project_settings = None

        self._placeholder_errors = []

        self._link_types = None
        self._link_types_project = None

        self._event_system = EventSystem()

        self.clear_shared_data()
        self.clear_shared_populate_data()

    def get_loaders_by_name(self):
        if self._loaders_by_name is None:
            self._loaders_by_name = get_loaders_by_name()
        return self._loaders_by_name

    def get_link_types(self):
        """Link types available in the current project.

        The result is cached per project, so building load placeholder
        options does not query the server on every call.

        Returns:
            list[dict[str, Any]]: Link types of the project.

        """
        project_name = self.project_name
        if (
            self._link_types is None
            or self._link_types_project != project_name
        ):
            self._link_types = ayon_api.get_link_types(project_name)
            self._link_types_project = project_name
        return self._link_types

    def get_linked_folder_entities(
        self,
        link_type: Optional[str],
        folder_path_regex: Optional[str],
    ):
        if not link_type:
            return []
        project_name = self.project_name
        folder_entity = self.current_folder_entity
        if not folder_entity:
            return []
        links = get_folder_links(
            project_name,
            folder_entity["id"], link_types=[link_type], link_direction="in"
        )
        linked_folder_ids = {
            link["entityId"]
            for link in links
            if link["entityType"] == "folder"
        }
        if not linked_folder_ids:
            return []

        return list(get_folders(
            project_name,
            folder_path_regex=folder_path_regex,
            folder_ids=linked_folder_ids,
        ))

    def _collect_creators(self):
        self._creators_by_name = {
            identifier: creator
            for identifier, creator
            in self.create_context.manual_creators.items()
            # Do not list HiddenCreator even though it is a 'manual creator'
            if not isinstance(creator, HiddenCreator)
        }

    def get_creators_by_name(self):
        if self._creators_by_name is None:
            self._collect_creators()

        return self._creators_by_name

    def _get_shared_data_lock(self):
        """Return lock protecting ``_shared_data`` across background reads."""
        lock = getattr(self, "_shared_data_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._shared_data_lock = lock
        return lock

    def get_shared_data(self, key):
        """Receive shared data across plugins and placeholders.

        This can be used to scroll scene only once to look for placeholder
        items if the storing is unified but each placeholder plugin would have
        to call it again.

        Args:
            key (str): Key under which are shared data stored.

        Returns:
            Union[None, Any]: None if key was not set.
        """

        with self._get_shared_data_lock():
            return self._shared_data.get(key)

    def set_shared_data(self, key, value):
        """Store share data across plugins and placeholders.

        Store data that can be afterwards accessed from any future call. It
        is good practice to check if the same value is not already stored under
        different key or if the key is not already used for something else.

        Key should be self-explanatory to content.
        - wrong: 'folder'
        - good: 'folder_name'

        Args:
            key (str): Key under which is key stored.
            value (Any): Value that should be stored under the key.
        """

        with self._get_shared_data_lock():
            self._shared_data[key] = value

    def clear_shared_data(self):
        """Clear shared data.

        Method only clear shared data to default state.
        """

        with self._get_shared_data_lock():
            self._shared_data = {}

    def clear_shared_populate_data(self):
        """Receive shared data across plugins and placeholders.

        These data are cleared after each loop of populating of template.

        This can be used to scroll scene only once to look for placeholder
        items if the storing is unified but each placeholder plugin would have
        to call it again.

        Args:
            key (str): Key under which are shared data stored.

        Returns:
            Union[None, Any]: None if key was not set.
        """

        self._shared_populate_data = {}

    def get_shared_populate_data(self, key):
        """Store share populate data across plugins and placeholders.

        These data are cleared after each loop of populating of template.

        Store data that can be afterwards accessed from any future call. It
        is good practice to check if the same value is not already stored under
        different key or if the key is not already used for something else.

        Key should be self-explanatory to content.
        - wrong: 'folder'
        - good: 'folder_path'

        Args:
            key (str): Key under which is key stored.
            value (Any): Value that should be stored under the key.

        Returns:
            Union[None, Any]: Stored value, or None when the cache is being
                bypassed for a forced scene scan.
        """

        if self._shared_populate_cache_ignored:
            return None
        return self._shared_populate_data.get(key)

    def set_shared_populate_data(self, key, value):
        """Store share populate data across plugins and placeholders.

        These data are cleared after each loop of populating of template.

        Store data that can be afterwards accessed from any future call. It
        is good practice to check if the same value is not already stored under
        different key or if the key is not already used for something else.

        Key should be self-explanatory to content.
        - wrong: 'folder'
        - good: 'folder_path'

        Args:
            key (str): Key under which is key stored.
            value (Any): Value that should be stored under the key.
        """

        self._shared_populate_data[key] = value

    @contextmanager
    def _ignore_shared_populate_cache(self):
        """Temporarily make plugins rebuild their scene-scan cache.

        While active, ``get_shared_populate_data`` returns ``None`` so
        integrations scan the scene and replace their cached values through
        ``set_shared_populate_data``. Other shared populate data is left
        untouched.
        """
        previous = self._shared_populate_cache_ignored
        self._shared_populate_cache_ignored = True
        try:
            yield
        finally:
            self._shared_populate_cache_ignored = previous

    @property
    def placeholder_plugins(self):
        """Access to initialized placeholder plugins.

        Returns:
            List[PlaceholderPlugin]: Initialized plugins available for host.
        """

        if self._placeholder_plugins is None:
            placeholder_plugins = {}
            for cls in self.get_placeholder_plugin_classes():
                try:
                    plugin = cls(self)
                    placeholder_plugins[plugin.identifier] = plugin

                except Exception:
                    self.log.warning(
                        "Failed to initialize placeholder plugin {}".format(
                            cls.__name__
                        ),
                        exc_info=True
                    )

            self._placeholder_plugins = placeholder_plugins
        return self._placeholder_plugins

    def create_placeholder(self, plugin_identifier, placeholder_data):
        """Create new placeholder using plugin identifier and data.

        Args:
            plugin_identifier (str): Identifier of plugin. That's how builder
                know which plugin should be used.
            placeholder_data (Dict[str, Any]): Placeholder item data. They
                should match options required by the plugin.

        Returns:
            PlaceholderItem: Created placeholder item.
        """

        plugin = self.placeholder_plugins[plugin_identifier]
        return plugin.create_placeholder(placeholder_data)

    def get_placeholders(self, force_refresh=False):
        """Collect placeholder items from scene.

        Each placeholder plugin can collect it's placeholders and return them.
        This method does not use cached values but always go through the scene.
        A plugin that fails to collect its placeholders is skipped, so one
        broken plugin does not hide placeholders of other plugins. Use
        'get_placeholder_errors' to get the errors of the last collection.

        Args:
            force_refresh (bool): Make plugins ignore their cached scene scan
                in shared populate data for this collection. The cache is
                updated again while collecting, instead of being cleared.

        Returns:
            List[PlaceholderItem]: Sorted placeholder items.

        Note:
            This method performs a single collection pass. ``force_refresh``
            only changes whether integrations reuse their cached scan; it does
            not collect twice.
        """

        if not force_refresh:
            return self._collect_placeholders()
        with self._ignore_shared_populate_cache():
            return self._collect_placeholders()

    def _collect_placeholders(self):
        placeholders = []
        errors = []
        for placeholder_plugin in self.placeholder_plugins.values():
            try:
                result = placeholder_plugin.collect_placeholders()
            except Exception as exc:
                self.log.warning(
                    "Failed to collect placeholders with plugin"
                    " '{}'.".format(placeholder_plugin.identifier),
                    exc_info=True
                )
                errors.append(
                    "Plugin '{}' failed: {}".format(
                        placeholder_plugin.identifier, exc
                    )
                )
                continue
            if result:
                placeholders.extend(result)

        self._placeholder_errors = errors
        return list(sorted(
            placeholders,
            key=lambda placeholder: placeholder.order
        ))

    def get_placeholder_errors(self):
        """Return short error messages from last placeholder collection."""

        return list(getattr(self, "_placeholder_errors", []))

    def get_placeholder_by_scene_identifier(self, scene_identifier):
        """Find collected placeholder by its scene identifier."""
        for placeholder in self.get_placeholders():
            if placeholder.scene_identifier == scene_identifier:
                return placeholder
        return None

    def update_placeholder(self, placeholder_item, placeholder_data):
        """Update placeholder item with new data."""
        placeholder_item.plugin.update_placeholder(
            placeholder_item, placeholder_data
        )

    def delete_placeholder(self, placeholder_item):
        """Remove placeholder from the scene."""
        placeholder_item.plugin.delete_placeholder(placeholder_item)

    def select_placeholder(self, placeholder_item):
        """Select placeholder in the host scene."""
        placeholder_item.plugin.select_placeholder(placeholder_item)

    def repopulate_placeholder(self, placeholder_item):
        """Re-run placeholder, falling back to 'populate_placeholder'."""
        plugin = placeholder_item.plugin
        if plugin.is_method_implemented("repopulate_placeholder"):
            plugin.repopulate_placeholder(placeholder_item)
        else:
            plugin.populate_placeholder(placeholder_item)

    def _backwards_compatibility_build_template(func):
        """Decorator for backwards compatibility of build_template method.

        This decorator keeps legacy build behavior as default while allowing
        explicit use of a TemplatePreset for the new behavior.

        If a TemplatePreset is explicitly passed (or provided via
        ``preset=``), the wrapped method (new implementation) is executed.
        Otherwise, execution is delegated to ``old_build_template``.

        It supports either a
        TemplatePreset object or the old parameters (template_path,
        level_limit,keep_placeholders, create_first_version,
        workfile_creation_enabled).
        It checks the type of the first argument and calls the appropriate
        implementation based on that.

        The function is also marked with an attribute 'has_preset' set to True,
            which can be used to check if the function is using the new
            signature or is using the old signature. That should allow addons
            to adapt to new signature.
            >>> if getattr(build_template, "has_preset", True):
            >>>     # New signature is used
            >>>     build_template(preset)
            >>> else:
            >>>     # Old signature is used
            >>>     build_template(template_path, level_limit, ...)

        Args:
            func (Callable): The original build_template method.

    """
        @wraps(func)
        def inner(self, *args, **kwargs):
            if "preset" in kwargs:
                preset = kwargs["preset"]
                return func(self, preset=preset)

            if (
                len(args) == 1
                and isinstance(args[0], TemplatePreset)
            ):
                return func(self, args[0])

            # Legacy API fallback.
            return self.old_build_template(*args, **kwargs)

        setattr(inner, "has_preset", True)
        return inner

    @overload
    def build_template(
        self, preset: TemplatePreset | None
    ) -> list[PlaceholderItem]:
        """Build the workfile template from a preset.

        Args:
            preset (TemplatePreset | None): Template preset to use. To use
                default implementation use 'preset=None'.

        Returns:
            list[PlaceholderItem]: Placeholders processed by the build.

        """
        pass

    @overload
    def build_template(
        self,
        template_path=None,
        level_limit=None,
        keep_placeholders=None,
        create_first_version=None,
        workfile_creation_enabled=False
    ):
        """Main callback for building workfile from template path.

        Todo:
            Handle report of populated placeholders from
                'populate_scene_placeholders' to be shown to a user.

        Args:
            template_path (str): Path to a template file with placeholders.
                Template from settings 'get_template_preset' used when not
                passed.
            level_limit (int): Limit of populate loops. Related to
                'populate_scene_placeholders' method.
            keep_placeholders (bool): Add flag to placeholder data for
                hosts to decide if they want to remove
                placeholder after it is used.
            create_first_version (bool): Create first version of a workfile.
                 When set to True, this option initiates the saving of the
                 workfile for an initial version. It will skip saving if
                 a version already exists.
            workfile_creation_enabled (bool): Whether the call is part of
                creating a new workfile.
                When True, we only build if the current file is not
                an existing saved workfile but a "new" file. Basically when
                enabled we assume the user tries to load it only into a
                "New File" (unsaved empty workfile).
                When False, the default value, we assume we explicitly want to
                build the template in our current scene regardless of current
                scene state.

        """
        pass

    @_backwards_compatibility_build_template
    def build_template(
        self,
        preset: TemplatePreset | None,
    ) -> list[PlaceholderItem]:
        """Build the workfile template from a preset.

        Args:
            preset (TemplatePreset | None): Template preset to use. To use
                default implementation use 'preset=None'.

        Returns:
            list[PlaceholderItem]: Placeholders processed by the build.

        """
        if preset is None:
            preset = self.get_template_preset()

        if not preset.profile:
            raise TemplateProfileNotFound(
                "No matching profile found for current context."
            )

        if not preset.has_valid_path():
            raise TemplateLoadFailed(
                f"Template path '{preset.path}' does not exist."
            )

        self.log.info(f"Building the workfile template: {preset.path}")
        self.import_template(preset.path)
        return self.populate_scene_placeholders(
            keep_placeholders=preset.keep_placeholder
        )

    def old_build_template(
        self,
        template_path=None,
        level_limit=None,
        keep_placeholders=None,
        create_first_version=None,
        workfile_creation_enabled=False
    ):
        """Legacy callback for building workfile from template path.
        Deprecated, use 'build_template' with 'preset' argument instead.

        Todo:
            Handle report of populated placeholders from
                'populate_scene_placeholders' to be shown to a user.

        Args:
            template_path (str): Path to a template file with placeholders.
                Template from settings 'get_template_preset' used when not
                passed.
            level_limit (int): Limit of populate loops. Related to
                'populate_scene_placeholders' method.
            keep_placeholders (bool): Add flag to placeholder data for
                hosts to decide if they want to remove
                placeholder after it is used.
            create_first_version (bool): Create first version of a workfile.
                 When set to True, this option initiates the saving of the
                 workfile for an initial version. It will skip saving if
                 a version already exists.
            workfile_creation_enabled (bool): Whether the call is part of
                creating a new workfile.
                When True, we only build if the current file is not
                an existing saved workfile but a "new" file. Basically when
                enabled we assume the user tries to load it only into a
                "New File" (unsaved empty workfile).
                When False, the default value, we assume we explicitly want to
                build the template in our current scene regardless of current
                scene state.

        """
        # More accurate variable name
        # - logic related to workfile creation should be moved out in future
        explicit_build_requested = not workfile_creation_enabled

        # Get default values if not provided
        if (
            template_path is None
            or keep_placeholders is None
            or create_first_version is None
        ):
            preset = self.get_template_preset()
            # Path may e.g. be none if there's no active workfile template
            # set for current context, which would indicate it's just disabled.
            # In that case, do nothing

            if not preset.profile:
                raise TemplateProfileNotFound(
                    "No matching profile found for current context."
                )

            if template_path is None:
                if not preset.has_valid_path():
                    raise TemplateLoadFailed(
                        f"Template path '{preset.path}' does not exist."
                    )
                template_path: str = preset.path
            if keep_placeholders is None:
                keep_placeholders: bool = preset.keep_placeholder
            if create_first_version is None:
                create_first_version: bool = preset.create_first_version

        # Build the template if we are explicitly requesting it or if it's
        # an unsaved "new file".
        is_new_file = not self.host.get_current_workfile()
        if is_new_file or explicit_build_requested:
            self.log.info(f"Building the workfile template: {template_path}")
            self.import_template(template_path)
            self.populate_scene_placeholders(
                level_limit, keep_placeholders)

        # Do not consider saving a first workfile version, if this is not set
        # to be a "workfile creation" or `create_first_version` is disabled.
        if explicit_build_requested or not create_first_version:
            return

        # If there is no existing workfile, save the first version
        workfile_path = self.get_workfile_path()
        if not os.path.exists(workfile_path):
            self.log.info("Saving first workfile: %s", workfile_path)
            save_next_version()
        else:
            self.log.info(
                "A workfile already exists. Skipping save of workfile as "
                "initial version.")

    def rebuild_template(self):
        """Go through existing placeholders in scene and update them.

        This could not make sense for all plugin types so this is optional
        logic for plugins.

        Note:
            Logic is not importing the template again but using placeholders
                that were already available. We should maybe change the method
                name.

        Question:
            Should this also handle subloops as it is possible that another
                template is loaded during processing?

        Returns:
            list[PlaceholderItem]: Placeholders that were processed, failed
                placeholders have errors in 'get_errors()'. Placeholders of
                plugins that do not support re-running are returned without
                being processed.
        """

        if not self.placeholder_plugins:
            self.log.info("There are no placeholder plugins available.")
            return []

        placeholders = self.get_placeholders(force_refresh=True)
        if not placeholders:
            self.log.info("No placeholders were found.")
            return []

        for placeholder in placeholders:
            plugin = placeholder.plugin
            if not (
                plugin.is_method_implemented("repopulate_placeholder")
                or plugin.is_method_implemented("populate_placeholder")
            ):
                self.log.info(
                    "Placeholder '{}' cannot be re-run: plugin '{}' does not"
                    " support it.".format(
                        placeholder.scene_identifier, plugin.identifier
                    )
                )
                continue
            self.emit_event(
                topic="template.placeholder_started",
                data={
                    "scene_identifier": placeholder.scene_identifier,
                    "order": placeholder.order,
                },
                source="builder",
            )
            start = time.perf_counter()
            try:
                self.repopulate_placeholder(placeholder)
            except Exception as exc:
                self.log.warning(
                    "Failed to run placeholder '{}'".format(
                        placeholder.scene_identifier
                    ),
                    exc_info=True,
                )
                placeholder.set_failed(exc)
            finally:
                placeholder.set_finished()
                self.emit_event(
                    topic="template.placeholder_finished",
                    data={
                        "scene_identifier": placeholder.scene_identifier,
                        "order": placeholder.order,
                        "duration": time.perf_counter() - start,
                        "error": "\n".join(placeholder.get_errors()),
                    },
                    source="builder",
                )

        self.clear_shared_populate_data()
        return placeholders

    def open_template(
        self,
        preset: TemplatePreset | None = None,
    ):
        """Open template file with registered host."""
        if preset is None:
            preset = self.get_template_preset()

        if not preset.has_valid_path():
            raise TemplateLoadFailed(
                f"Template path '{preset.path}' does not exist."
            )
        self.host.open_workfile(preset.path)

    @abstractmethod
    def import_template(self, template_path):
        """
        Import template in current host.

        Should load the content of template into scene so
        'populate_scene_placeholders' can be started.

        Args:
            template_path (str): Fullpath for current task and
                host's template file.
        """

        pass

    def get_workfile_path(self):
        """Return last known workfile path or the first workfile path create.

        Return:
            str: Last workfile path, or first version to create if none exist.
        """
        current_path = self.host.get_current_workfile()
        if current_path:
            return current_path
        project_name = self.project_name
        folder_entity = self.current_folder_entity
        task_entity = self.current_task_entity

        project_settings = self.project_settings
        project_entity = ayon_api.get_project(project_name)
        anatomy = Anatomy(project_name, project_entity=project_entity)

        template_key = get_workfile_template_key(
            project_name,
            task_entity["taskType"],
            self.host_name,
            project_settings=project_settings,
        )
        file_template = anatomy.get_template_item("work", template_key, "file")
        template_data = get_template_data(
            project_entity,
            folder_entity,
            task_entity,
            self.host_name,
            settings=project_settings,
        )
        workdir = get_workdir(
            project_entity,
            folder_entity,
            task_entity,
            self.host_name,
            anatomy=anatomy,
            template_key=template_key,
            project_settings=project_settings,
        )
        return get_last_workfile(
            workdir,
            file_template.template,
            template_data,
            set(self.host.get_workfile_extensions() or []),
            full_path=True,
        )

    def _prepare_placeholders(self, placeholders):
        """Run preparation part for placeholders on plugins.

        Args:
            placeholders (List[PlaceholderItem]): Placeholder items that will
                be processed.
        """

        # Prepare placeholder items by plugin
        plugins_by_identifier = {}
        placeholders_by_plugin_id = collections.defaultdict(list)
        for placeholder in placeholders:
            plugin = placeholder.plugin
            identifier = plugin.identifier
            plugins_by_identifier[identifier] = plugin
            placeholders_by_plugin_id[identifier].append(placeholder)

        # Plugin should prepare data for passed placeholders
        for identifier, placeholders in placeholders_by_plugin_id.items():
            plugin = plugins_by_identifier[identifier]
            plugin.prepare_placeholders(placeholders)

    def populate_scene_placeholders(
        self, level_limit=None, keep_placeholders=None
    ):
        """Find placeholders in scene using plugins and process them.

        This should happen after 'import_template'.

        The method intentionally collects placeholders more than once:

        1. Collect the current placeholders with a forced fresh scene scan.
        2. Populate them. A load/create placeholder may create or reveal new
           placeholder items while populating.
        3. Collect again to discover those new placeholders, then repeat until
           no new identifiers are found (or ``level_limit`` is reached).

        This is not duplicate work: the later collections only discover
        placeholders added by the previous population pass. Already processed
        placeholders are recognised by their ``scene_identifier`` and are not
        processed again.

        Args:
            level_limit (int): Limit of population loops. Default is 1000.
            keep_placeholders (bool): Add flag to placeholder data for
                hosts to decide if they want to remove
                placeholder after it is used.

        Returns:
            list[PlaceholderItem]: Placeholders processed by the build.
        """

        if not self.placeholder_plugins:
            self.log.warning("There are no placeholder plugins available.")
            return []

        placeholders = self.get_placeholders(force_refresh=True)
        if not placeholders:
            self.log.warning("No placeholders were found.")
            return []

        # Avoid infinite loop
        # - 1000 iterations of placeholders processing must be enough
        if not level_limit:
            level_limit = 1000

        placeholder_by_scene_id = {
            placeholder.scene_identifier: placeholder
            for placeholder in placeholders
        }
        all_processed = len(placeholders) == 0
        # Counter is checked at the end of a loop so the loop happens at least
        #   once.
        iter_counter = 0
        while not all_processed:
            filtered_placeholders = []
            for placeholder in placeholders:
                if placeholder.finished:
                    continue

                if placeholder.in_progress:
                    self.log.warning((
                        "Placeholder that should be processed"
                        " is already in progress."
                    ))
                    continue

                # add flag for keeping placeholders in scene
                # after they are processed
                placeholder.data["keep_placeholder"] = keep_placeholders

                filtered_placeholders.append(placeholder)

            self._prepare_placeholders(filtered_placeholders)

            for placeholder in filtered_placeholders:
                placeholder.set_in_progress()
                placeholder_plugin = placeholder.plugin
                try:
                    placeholder_plugin.populate_placeholder(placeholder)

                except Exception as exc:
                    self.log.warning(
                        (
                            "Failed to process placeholder {} with plugin {}"
                        ).format(
                            placeholder.scene_identifier,
                            placeholder_plugin.__class__.__name__
                        ),
                        exc_info=True
                    )
                    placeholder.set_failed(exc)

                placeholder.set_finished()

            # Trigger on_depth_processed event
            self.emit_event(
                topic="template.depth_processed",
                data={
                    "depth": iter_counter,
                    "placeholders_by_scene_id": placeholder_by_scene_id
                },
                source="builder"
            )

            # Clear shared data before getting new placeholders
            self.clear_shared_populate_data()

            iter_counter += 1
            if iter_counter >= level_limit:
                break

            all_processed = True
            collected_placeholders = self.get_placeholders()
            for placeholder in collected_placeholders:
                identifier = placeholder.scene_identifier
                if identifier in placeholder_by_scene_id:
                    continue

                all_processed = False
                placeholder_by_scene_id[identifier] = placeholder
                placeholders.append(placeholder)

        # Trigger on_finished event
        self.emit_event(
            topic="template.finished",
            data={
                "depth": iter_counter,
                "placeholders_by_scene_id": placeholder_by_scene_id,
            },
            source="builder"
        )

        self.refresh()
        return placeholders

    def _get_build_profiles(self):
        """Get build profiles for workfile build template path.

        Returns:
            List[Dict[str, Any]]: Profiles for template path resolving.
        """

        return (
            self.project_settings
            [self.host_name]
            ["templated_workfile_build"]
            ["profiles"]
        )

    def trigger_on_app_launch(
        self, preset: TemplatePreset | None = None
    ) -> None:
        """
        Trigger template build on application launch if the preset allows it.

        Args:
            preset (TemplatePreset | None): The template preset to use for
                building the workfile template. If not provided, the default
                template preset will be used.

        """
        if preset is None:
            preset = self.get_template_preset()

        if not preset.execute_on_app_launch:
            return

        if not preset.has_valid_path():
            return

        self.build_template(preset=preset)
        if preset.create_first_version:
            workfile_path = self.get_workfile_path()
            if not os.path.exists(workfile_path):
                self.log.info("Saving first workfile: %s", workfile_path)
                save_next_version()

    def trigger_on_new_file(
        self, preset: TemplatePreset | None = None
    ) -> None:
        """
        Trigger template build on new file creation if the preset allows it.

        Args:
            preset (TemplatePreset | None): The template preset to use for
                building the workfile template. If not provided, the default
                template preset will be used.

        """
        if preset is None:
            preset = self.get_template_preset()

        if not preset.execute_on_new_file:
            return

        if not preset.has_valid_path():
            return

        self.build_template(preset=preset)
        if preset.create_first_version:
            workfile_path = self.get_workfile_path()
            if not os.path.exists(workfile_path):
                self.log.info("Saving first workfile: %s", workfile_path)
                save_next_version()

    def create_first_workfile_version(
        self, preset: TemplatePreset | None = None
    ) -> None:
        """Create first workfile version from template if the preset allows it.

        Args:
            preset (TemplatePreset | None): The template preset to use for
                building the workfile template. If not provided, the default
                template preset will be used.

        """
        if preset is None:
            preset = self.get_template_preset()
        if not preset.has_valid_path():
            return

        self.build_template(preset=preset)
        if preset.create_first_version:
            workfile_path = self.get_workfile_path()
            if not os.path.exists(workfile_path):
                self.log.info("Saving first workfile: %s", workfile_path)
                save_next_version()

    def get_template_preset(self) -> TemplatePreset:
        """Unified way how template preset is received using settings.

        Method is dependent on '_get_build_profiles' which should return filter
        profiles to resolve path to a template. Default implementation looks
        into host settings:
        - 'project_settings/{host name}/templated_workfile_build/profiles'

        Returns:
            TemplatePreset: Template preset object with:
                - `path`: Resolved template filesystem path.
                - `keep_placeholder`: Whether placeholders should remain
                    after processing.
                - `create_first_version`: Whether first workfile version
                    should be created in workfile-creation flow.
                - `execute_on_app_launch`: Whether template should be executed
                    on application launch.
                - `execute_on_new_file`: Whether template should be executed
                    on new file creation.
                - `profile`: Defensive copy of the matched profile from
                    project settings.

                Note:
                    `profile["path"]` contains the unresolved value from
                    settings, while `path` contains the resolved filesystem
                    path.

        Raises:
            TemplateProfileNotFound: When profiles are not filled.
            TemplateLoadFailed: Profile was found but path is not set.
            TemplateNotFound: Path was set but file does not exist.
        """
        build_profiles = self._get_build_profiles()
        if not build_profiles:
            return TemplatePreset()

        task_type = None
        if any(profile.get("task_types") for profile in build_profiles):
            task_type = self.current_task_type

        folder_type = None
        if any(profile.get("folder_types") for profile in build_profiles):
            folder_entity = self.current_folder_entity
            if folder_entity:
                folder_type = folder_entity["folderType"]

        filter_data = {
            "task_types": task_type,
            "task_names": self.current_task_name,
            "folder_types": folder_type,
            "folder_paths": self.current_folder_path,
        }

        profile = filter_profiles(
            build_profiles,
            filter_data,
            logger=self.log
        )
        if not profile:
            return TemplatePreset()

        path = profile["path"]
        # resolve path from ayon entity url
        resolved_path = self.resolve_template_path(path)

        # switch to remove placeholders after they are used
        keep_placeholder = profile.get("keep_placeholder")
        create_first_version = profile.get("create_first_version")

        # backward compatibility, since default is True
        if keep_placeholder is None:
            keep_placeholder = True
        if create_first_version is None:
            create_first_version = True

        if resolved_path:
            resolved_path = os.path.normpath(resolved_path)

        return TemplatePreset(
            path=resolved_path,
            keep_placeholder=keep_placeholder,
            create_first_version=create_first_version,
            execute_on_app_launch=profile.get("execute_on_app_launch", False),
            execute_on_new_file=profile.get("execute_on_new_file", False),
            profile=copy.deepcopy(profile)
        )

    def resolve_template_path(self, path, fill_data=None) -> str:
        """Resolve the template path.

        By default, this:
          - Resolves AYON entity URI to a filesystem path
          - Returns path directly if it exists on disk.
          - Resolves template keys through anatomy and environment variables.

        This can be overridden in host integrations to perform additional
        resolving over the template. Like, `hou.text.expandString` in Houdini.
        It's recommended to still call the super().resolve_template_path()
        to ensure the basic resolving is done across all integrations.

        Arguments:
            path (str): The input path.
            fill_data (dict[str, str]): Deprecated. This is computed inside
                the method using the current environment and project settings.
                Used to be the data to use for template formatting.

        Returns:
            str: The resolved path.

        """

        # If the path is an AYON entity URI, then resolve the filepath
        # through the backend
        if path.startswith("ayon+entity://") or path.startswith("ayon://"):
            # This is a special case where the path is an AYON entity URI
            # We need to resolve it to a filesystem path
            resolved_path = resolve_entity_uri(path)
            return resolved_path

        # If the path is set and it's found on disk, return it directly
        if path and os.path.exists(path):
            return path

        # We may have path for another platform, like C:/path/to/file
        # or a path with template keys, like {project[code]} or both.
        # Try to fill path with environments and anatomy roots
        project_name = self.project_name
        anatomy = Anatomy(project_name)

        # Simple check whether the path contains any template keys
        if "{" in path:
            fill_data = {
                key: value
                for key, value in os.environ.items()
            }
            fill_data["root"] = anatomy.roots
            fill_data["project"] = {
                "name": project_name,
                "code": anatomy.project_code,
            }

            # Format the template using local fill data
            result = StringTemplate.format_template(path, fill_data)
            if not result.solved:
                return path

            path = result.normalized()
            if os.path.exists(path):
                return path

        # If the path were set in settings using a Windows path and we
        # are now on a Linux system, we try to convert the solved path to
        # the current platform.
        while True:
            try:
                solved_path = anatomy.path_remapper(path)
            except KeyError as missing_key:
                raise KeyError(
                    f"Could not solve key '{missing_key}'"
                    f" in template path '{path}'"
                )

            if solved_path is None:
                solved_path = path
            if solved_path == path:
                break
            path = solved_path

        solved_path = os.path.normpath(solved_path)
        return solved_path

    def emit_event(self, topic, data=None, source=None) -> Event:
        return self._event_system.emit(topic, data, source)

    def add_event_callback(self, topic, callback, order=None):
        return self._event_system.add_callback(topic, callback, order=order)

    def add_on_finished_callback(
        self, callback, order=None
    ) -> EventCallback:
        return self.add_event_callback(
            topic="template.finished",
            callback=callback,
            order=order
        )

    def add_on_depth_processed_callback(
        self, callback, order=None
    ) -> EventCallback:
        return self.add_event_callback(
            topic="template.depth_processed",
            callback=callback,
            order=order
        )


_DEFAULT_LOAD_NAME_RE = re.compile(
    r"^(context|linked|all)_(?:.+_)?(folder|folders|asset|assets)$"
)
_SCENE_ID_SPLIT_RE = re.compile(r"[|/]")


def _get_short_scene_identifier(scene_identifier: str) -> str:
    """Return the leaf node name from a hierarchical scene identifier."""
    parts = [
        part for part in _SCENE_ID_SPLIT_RE.split(scene_identifier) if part
    ]
    return parts[-1] if parts else scene_identifier


def _is_default_placeholder_name(
    plugin: PlaceholderPlugin, leaf_name: str
) -> bool:
    """Return True when the leaf node still has an auto-generated name."""
    candidate = leaf_name
    if "." in leaf_name:
        # Nuke prefixes nodes inside groups ('Group1.PLACEHOLDER1'), while
        #   Blender appends numeric suffixes ('fake_load.001').
        tail = leaf_name.rsplit(".", 1)[-1]
        if tail and not tail.isdigit():
            candidate = tail

    base = re.sub(r"(?:\.\d+|\d+)$", "", candidate).lower()
    return (
        base == "placeholder"
        or (
            bool(plugin.identifier)
            and base == plugin.identifier.replace(".", "_").lower()
        )
        or (
            isinstance(plugin, PlaceholderLoadMixin)
            and bool(_DEFAULT_LOAD_NAME_RE.match(base))
        )
    )


class PlaceholderPlugin(ABC):
    """Plugin which care about handling of placeholder items logic.

    Plugin create and update placeholders in scene and populate them on
    template import. Populating means that based on placeholder data happens
    a logic in the scene. Most common logic is to load representation using
    loaders or to create instances in scene.
    """

    # Attribute 'skip_discovery' is used during discovery phase to skip
    #   plugins, which can be used to mark base plugins that should not be
    #   considered as plugins "to use". The discovery logic does NOT use
    #   the attribute value from parent classes. Each base class has to define
    #   the attribute again.
    skip_discovery = True

    label = None
    # Icon definition used in UI. Can be any value supported by
    #   'ayon_core.tools.utils.get_qt_icon'. E.g.
    #   {"type": "material-symbols", "name": "download", "color": "#FFFFFF"}
    icon = None
    _log = None

    def __init__(self, builder):
        self._builder = builder

    @property
    def builder(self):
        """Access to builder which initialized the plugin.

        Returns:
            AbstractTemplateBuilder: Loader of template build.
        """

        return self._builder

    @property
    def project_name(self):
        return self._builder.project_name

    @property
    def log(self):
        """Dynamically created logger for the plugin."""

        if self._log is None:
            self._log = Logger.get_logger(repr(self))
        return self._log

    @property
    def identifier(self):
        """Identifier which will be stored to placeholder.

        Default implementation uses class name.

        Returns:
            str: Unique identifier of placeholder plugin.
        """

        return self.__class__.__name__

    @abstractmethod
    def create_placeholder(self, placeholder_data):
        """Create new placeholder in scene and get it's item.

        It matters on the plugin implementation if placeholder will use
        selection in scene or create new node.

        Args:
            placeholder_data (Dict[str, Any]): Data that were created
                based on attribute definitions from 'get_placeholder_options'.

        Returns:
            PlaceholderItem: Created placeholder item.
        """

        pass

    @abstractmethod
    def update_placeholder(self, placeholder_item, placeholder_data):
        """Update placeholder item with new data.

        New data should be propagated to object of placeholder item itself
        and also into the scene.

        Reason:
            Some placeholder plugins may require some special way how the
            updates should be propagated to object.

        Args:
            placeholder_item (PlaceholderItem): Object of placeholder that
                should be updated.
            placeholder_data (Dict[str, Any]): Data related to placeholder.
                Should match plugin options.
        """

        pass

    @abstractmethod
    def collect_placeholders(self):
        """Collect placeholders from scene.

        Returns:
            List[PlaceholderItem]: Placeholder objects.
        """

        pass

    def get_placeholder_options(self, options=None):
        """Placeholder options for data showed.

        Returns:
            List[AbstractAttrDef]: Attribute definitions of
                placeholder options.
        """

        return []

    def get_placeholder_keys(self):
        """Get placeholder keys that are stored in scene.

        Returns:
            Set[str]: Key of placeholder keys that are stored in scene.
        """

        option_keys = get_attributes_keys(self.get_placeholder_options())
        option_keys.add("plugin_identifier")
        return option_keys

    def get_placeholder_label(self, placeholder_item):
        """Return human readable label of a single placeholder item."""
        leaf_name = _get_short_scene_identifier(
            placeholder_item.scene_identifier
        )
        if _is_default_placeholder_name(self, leaf_name):
            if isinstance(self, PlaceholderLoadMixin):
                label = self.get_load_placeholder_label(placeholder_item)
                if label:
                    return label
            elif isinstance(self, PlaceholderCreateMixin):
                label = self.get_create_placeholder_label(placeholder_item)
                if label:
                    return label
        return leaf_name

    def get_placeholder_preview(self, placeholder_data):
        """Preview what the placeholder would do with current UI options."""
        if isinstance(self, PlaceholderLoadMixin):
            return self.get_load_placeholder_preview(placeholder_data)

        if isinstance(self, PlaceholderCreateMixin):
            return self.get_create_placeholder_preview(placeholder_data)

        return None

    def get_placeholder_completions(self, placeholder_data):
        """Return completion suggestions by option key for text inputs."""
        if isinstance(self, PlaceholderLoadMixin):
            return self.get_load_placeholder_completions(placeholder_data)

        return {}

    def get_placeholder_enum_items(
        self, placeholder_data, reset_invalid_representation=False
    ):
        """Dynamic enum items for placeholder options by option key."""
        if isinstance(self, PlaceholderLoadMixin):
            return self.get_load_placeholder_enum_items(
                placeholder_data,
                reset_invalid_representation=reset_invalid_representation,
            )

        return {}

    def get_placeholder_presets(self) -> list[PlaceholderPreset]:
        """Default presets suggested for the current context folder."""
        if isinstance(self, PlaceholderLoadMixin):
            return self.get_load_placeholder_presets()

        return []

    def get_default_placeholder_presets(self) -> list[PlaceholderPreset]:
        """Host-supported default presets independent of scene context."""
        if isinstance(self, PlaceholderLoadMixin):
            return self.get_load_default_presets()

        return [
            PlaceholderPreset(
                label=self.label or self.identifier,
                description="Create with default settings",
                group="Default",
                data={},
            )
        ]

    def get_placeholder_loader_args_items(
        self, placeholder_data, preserve_existing=False
    ):
        """Enum items for loader arguments of the selected loader."""
        if isinstance(self, PlaceholderLoadMixin):
            return self.get_load_placeholder_loader_args_items(
                placeholder_data, preserve_existing=preserve_existing
            )

        return None

    def delete_placeholder(self, placeholder_item):
        """Remove placeholder from the scene."""
        self.log.debug("Delete of placeholder is not implemented.")

    def select_placeholder(self, placeholder_item):
        """Select placeholder in the host scene."""
        self.log.debug("Select of placeholder is not implemented.")

    @classmethod
    def is_method_implemented(cls, method_name):
        """Check whether the plugin overrides a method on the base class."""
        method = getattr(cls, method_name, None)
        if method is None:
            return False

        for base_cls in (
            PlaceholderPlugin, PlaceholderLoadMixin, PlaceholderCreateMixin
        ):
            if method is getattr(base_cls, method_name, None):
                return False
        return True

    def prepare_placeholders(self, placeholders):
        """Preparation part of placeholders.

        Args:
            placeholders (List[PlaceholderItem]): List of placeholders that
                will be processed.
        """

        pass

    @abstractmethod
    def populate_placeholder(self, placeholder):
        """Process single placeholder item.

        Processing of placeholders is defined by their order thus can't be
        processed in batch.

        Args:
            placeholder (PlaceholderItem): Placeholder that should be
                processed.
        """

        pass

    def repopulate_placeholder(self, placeholder):
        """Update scene with current context for passed placeholder.

        Can be used to re-run placeholder logic (if it make sense).
        """

        pass

    def get_plugin_shared_data(self, key):
        """Receive shared data across plugin and placeholders.

        Using shared data from builder but stored under plugin identifier.

        Args:
            key (str): Key under which are shared data stored.

        Returns:
            Union[None, Any]: None if key was not set.
        """

        plugin_data = self.builder.get_shared_data(self.identifier)
        if plugin_data is None:
            return None
        return plugin_data.get(key)

    def set_plugin_shared_data(self, key, value):
        """Store share data across plugin and placeholders.

        Using shared data from builder but stored under plugin identifier.

        Key should be self-explanatory to content.
        - wrong: 'folder'
        - good: 'folder_path'

        Args:
            key (str): Key under which is key stored.
            value (Any): Value that should be stored under the key.
        """

        plugin_data = self.builder.get_shared_data(self.identifier)
        if plugin_data is None:
            plugin_data = {}
        plugin_data[key] = value
        self.builder.set_shared_data(self.identifier, plugin_data)

    def get_plugin_shared_populate_data(self, key):
        """Receive shared data across plugin and placeholders.

        Using shared populate data from builder but stored under plugin
        identifier.

        Shared populate data are cleaned up during populate while loop.

        Args:
            key (str): Key under which are shared data stored.

        Returns:
            Union[None, Any]: None if key was not set.
        """

        plugin_data = self.builder.get_shared_populate_data(self.identifier)
        if plugin_data is None:
            return None
        return plugin_data.get(key)

    def set_plugin_shared_populate_data(self, key, value):
        """Store share data across plugin and placeholders.

        Using shared data from builder but stored under plugin identifier.

        Key should be self-explanatory to content.
        - wrong: 'folder'
        - good: 'folder_path'

        Shared populate data are cleaned up during populate while loop.

        Args:
            key (str): Key under which is key stored.
            value (Any): Value that should be stored under the key.
        """

        plugin_data = self.builder.get_shared_populate_data(self.identifier)
        if plugin_data is None:
            plugin_data = {}
        plugin_data[key] = value
        self.builder.set_shared_populate_data(self.identifier, plugin_data)


class PlaceholderItem(object):
    """Item representing single item in scene that is a placeholder to process.

    Items are always created and updated by their plugins. Each plugin can use
    modified class of 'PlaceholderItem' but only to add more options instead of
    new other.

    Scene identifier is used to avoid processing of the placeholder item
    multiple times so must be unique across whole workfile builder.

    Args:
        scene_identifier (str): Unique scene identifier. If placeholder is
            created from the same "node" it must have same identifier.
        data (Dict[str, Any]): Data related to placeholder. They're defined
            by plugin.
        plugin (PlaceholderPlugin): Plugin which created the placeholder item.
    """

    default_order = 100

    def __init__(self, scene_identifier, data, plugin):
        self._log = None
        self._scene_identifier = scene_identifier
        self._data = data
        self._plugin = plugin

        # Keep track about state of Placeholder process
        self._state = 0

        # Error messages to be shown in UI
        # - all other messages should be logged
        self._errors = []  # -> List[str]

    @property
    def plugin(self):
        """Access to plugin which created placeholder.

        Returns:
            PlaceholderPlugin: Plugin object.
        """

        return self._plugin

    @property
    def builder(self):
        """Access to builder.

        Returns:
            AbstractTemplateBuilder: Builder which is the top part of
                placeholder.
        """

        return self.plugin.builder

    @property
    def data(self):
        """Placeholder data which can modify how placeholder is processed.

        Possible general keys
        - order: Can define the order in which is placeholder processed.
                    Lower == earlier.

        Other keys are defined by placeholder and should validate them on item
        creation.

        Returns:
            Dict[str, Any]: Placeholder item data.
        """

        return self._data

    def to_dict(self):
        """Create copy of item's data.

        Returns:
            Dict[str, Any]: Placeholder data.
        """

        return copy.deepcopy(self.data)

    @property
    def log(self):
        if self._log is None:
            self._log = Logger.get_logger(repr(self))
        return self._log

    def __repr__(self):
        return "< {} {} >".format(
            self.__class__.__name__,
            self._scene_identifier
        )

    @property
    def order(self):
        """Order of item processing."""

        order = self._data.get("order")
        if order is None:
            return self.default_order
        return order

    @property
    def scene_identifier(self):
        return self._scene_identifier

    @property
    def finished(self):
        """Item was already processed."""

        return self._state == 2

    @property
    def in_progress(self):
        """Processing is in progress."""

        return self._state == 1

    def set_in_progress(self):
        """Change to in progress state."""

        self._state = 1

    def set_finished(self):
        """Change to finished state."""

        self._state = 2

    def set_failed(self, exception):
        self.add_error(str(exception))

    def add_error(self, error):
        """Set placeholder item as failed and mark it as finished."""

        self._errors.append(error)

    def get_errors(self):
        """Exception with which the placeholder process failed.

        Gives ability to access the exception.
        """

        return self._errors


_LOAD_PREVIEW_REPRE_FIELDS = {"id", "name", "versionId", "context", "attrib"}


@dataclass
class _LoadQueryResult:
    """Entities matching options of a load placeholder.

    Attributes:
        folder_entities_by_id (dict[str, dict]): Folder entities matching
            builder type and folder filter.
        product_entities_by_id (dict[str, dict]): Product entities matching
            product base type and product filter.
        version_entities_by_id (dict[str, dict]): Last version entities of
            matching products.
        representation_entities (list[dict]): Representation entities of
            matching versions.

    """
    folder_entities_by_id: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    product_entities_by_id: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    version_entities_by_id: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    representation_entities: list[dict[str, Any]] = field(
        default_factory=list
    )


def _filter_load_query_result(
    result: _LoadQueryResult, placeholder_data: dict[str, Any]
) -> _LoadQueryResult:
    """Filter an unfiltered ``_LoadQueryResult`` by product & repre."""
    product_name_value = placeholder_data.get("product_name")
    if product_name_value:
        product_regex = re.compile(product_name_value)
        product_entities_by_id = {
            pid: p
            for pid, p in result.product_entities_by_id.items()
            if product_regex.match(p["name"])
        }
    else:
        product_entities_by_id = dict(result.product_entities_by_id)

    version_entities_by_id = {
        vid: v
        for vid, v in result.version_entities_by_id.items()
        if v.get("productId") in product_entities_by_id
    }
    representation_name = placeholder_data.get("representation")
    representation_entities = [
        repre
        for repre in result.representation_entities
        if repre.get("versionId") in version_entities_by_id
        and (
            not representation_name
            or repre.get("name") == representation_name
        )
    ]
    return _LoadQueryResult(
        folder_entities_by_id=result.folder_entities_by_id,
        product_entities_by_id=product_entities_by_id,
        version_entities_by_id=version_entities_by_id,
        representation_entities=representation_entities,
    )


def _get_product_base_type(
    placeholder_data: dict[str, Any],
) -> Optional[str]:
    """Return product base type with legacy product_type/family fallback."""
    return (
        placeholder_data.get("product_base_type")
        or placeholder_data.get("product_type")
        or placeholder_data.get("family")
    )


def _get_representation_extension(
    repre_entity: dict[str, Any],
) -> Optional[str]:
    """Return normalized extension for a representation entity."""
    ext = repre_entity.get("context", {}).get("ext", "")
    if not ext:
        path = repre_entity.get("attrib", {}).get("path", "")
        if path:
            ext = os.path.splitext(path)[-1] or ""
    return ext.lstrip(".").lower()


def _is_loader_compatible_with_product_base_type(
    loader: Any, product_base_type: str
) -> bool:
    """Return whether a loader accepts the given product base type."""
    loader_types = getattr(loader, "product_base_types", None)
    if loader_types is None:
        loader_types = getattr(loader, "product_types", None)
    if loader_types is None:
        return True
    return "*" in loader_types or product_base_type in loader_types


def _is_loader_compatible_with_representation(
    loader: Any,
    representation_name: Optional[str],
    extensions: Optional[set[str]] = None,
) -> bool:
    """Return whether a loader accepts the representation and extensions."""
    if not representation_name:
        return True

    get_repres = getattr(loader, "get_representations", None)
    plugin_repres = (
        get_repres()
        if callable(get_repres)
        else getattr(loader, "representations", None)
    )
    if plugin_repres is not None:
        repres = set(plugin_repres)
        if "*" not in repres and representation_name not in repres:
            return False

    loader_exts = getattr(loader, "extensions", None)
    if loader_exts is None:
        return True

    allowed = {ext.lstrip(".").lower() for ext in loader_exts}
    if "*" in allowed:
        return True

    targets = {
        ext.lstrip(".").lower() for ext in (extensions or ()) if ext
    } or {representation_name.lstrip(".").lower()}
    return bool(targets & allowed)


def _get_legacy_opt_value(option: Any, key: str, default: Any = None) -> Any:
    """Read attribute/dict value from a legacy qargparse option object."""
    if isinstance(option, dict):
        return option.get(key, default)
    return getattr(option, key, default)


def _convert_legacy_loader_option(
    option: Any,
) -> Optional[attribute_definitions.AbstractAttrDef]:
    """Convert a legacy qargparse option object into an AbstractAttrDef."""
    name = _get_legacy_opt_value(option, "name")
    if not name:
        return None

    type_name = type(option).__name__
    label = _get_legacy_opt_value(option, "label") or name
    tooltip = _get_legacy_opt_value(option, "help")
    default = _get_legacy_opt_value(option, "default")
    enabled = _get_legacy_opt_value(option, "enabled", True)
    if enabled is None:
        enabled = True

    if type_name == "Boolean":
        return attribute_definitions.BoolDef(
            name,
            label=label,
            default=bool(default) if default is not None else False,
            tooltip=tooltip,
            enabled=bool(enabled),
        )
    if type_name == "Choice":
        items = list(_get_legacy_opt_value(option, "items") or [])
        if not items:
            return None
        return attribute_definitions.EnumDef(
            name,
            label=label,
            items=items,
            default=default if default in items else items[0],
            tooltip=tooltip,
            enabled=bool(enabled),
        )
    if type_name in ("Integer", "Float"):
        is_float = type_name == "Float"
        min_val = _get_legacy_opt_value(option, "min")
        max_val = _get_legacy_opt_value(option, "max")
        default_num = float(default or 0.0) if is_float else int(default or 0)
        kwargs: dict[str, Any] = {
            "label": label,
            "default": default_num,
            "decimals": 3 if is_float else 0,
            "tooltip": tooltip,
            "enabled": bool(enabled),
        }
        if min_val is not None:
            kwargs["minimum"] = float(min_val) if is_float else int(min_val)
        if max_val is not None:
            kwargs["maximum"] = float(max_val) if is_float else int(max_val)
        return attribute_definitions.NumberDef(name, **kwargs)
    if type_name in ("String", "Info"):
        return attribute_definitions.TextDef(
            name,
            label=label,
            default="" if default is None else str(default),
            placeholder=_get_legacy_opt_value(option, "placeholder"),
            tooltip=tooltip,
            enabled=bool(enabled) and type_name != "Info",
        )
    return None


def _get_loader_option_defs(
    loader: Any,
) -> list[attribute_definitions.AbstractAttrDef]:
    """Return deduplicated AbstractAttrDef copies defined by ``loader``."""
    raw_options = None
    get_options = getattr(loader, "get_options", None)
    if callable(get_options):
        try:
            raw_options = get_options([])
        except Exception:
            raw_options = None

    if not raw_options:
        raw_options = getattr(loader, "options", None) or []

    option_defs: list[attribute_definitions.AbstractAttrDef] = []
    seen_keys: set[str] = set()
    for opt in raw_options:
        if isinstance(opt, attribute_definitions.AbstractAttrDef):
            attr_def = copy.deepcopy(opt)
        else:
            attr_def = _convert_legacy_loader_option(opt)
            if attr_def is None:
                continue

        if attr_def.is_value_def:
            if attr_def.key in seen_keys:
                continue
            seen_keys.add(attr_def.key)
        option_defs.append(attr_def)
    return option_defs


def _build_loader_args_items_from_defs(
    option_defs: list[attribute_definitions.AbstractAttrDef],
) -> list[dict[str, Any]]:
    """Build EnumDef items from a loader's option definitions."""
    entries: list[dict[str, Any]] = []
    for opt in option_defs:
        if not opt.is_value_def:
            continue
        opt_label = opt.label or opt.key
        if isinstance(opt, attribute_definitions.EnumDef):
            for choice in opt.items:
                entries.append({
                    "label": f"{opt_label}: {choice['label']}",
                    "value": repr({opt.key: choice["value"]}),
                })
        elif isinstance(opt, attribute_definitions.BoolDef):
            for flag in (True, False):
                entries.append({
                    "label": f"{opt_label}: {flag}",
                    "value": repr({opt.key: flag}),
                })
        else:
            entries.append({
                "label": f"{opt_label}: {opt.default}",
                "value": repr({opt.key: opt.default}),
            })

    if not entries:
        return [{"label": "<No options>", "value": ""}]
    return [{"label": "<Default>", "value": ""}, *entries]


DEFAULT_LOAD_PRESET_PRODUCT_BASE_TYPES = (
    "animation",
    "camera",
    "layout",
    "look",
    "model",
    "pointcache",
    "rig",
    "usd",
)


class PlaceholderLoadMixin(object):
    """Mixin prepared for loading placeholder plugins.

    Implementation prepares options for placeholders with
    'get_load_plugin_options'.

    For placeholder population is implemented 'populate_load_placeholder'.

    PlaceholderItem can have implemented methods:
    - 'load_failed' - called when loading of one representation failed
    - 'load_succeed' - called when loading of one representation succeeded
    """

    default_preset_product_base_types = DEFAULT_LOAD_PRESET_PRODUCT_BASE_TYPES

    def _iter_sorted_loaders(self):
        """Yield ``(loader_name, loader)`` prioritized for current host."""
        loaders_by_name = self.builder.get_loaders_by_name()
        host_name = self.builder.host_name

        def loader_sort_key(item):
            loader_name, loader = item
            label = getattr(loader, "label", None) or loader_name
            hosts = getattr(loader, "hosts", None) or []
            if isinstance(hosts, str):
                hosts = [hosts]
            # Loaders explicitly marked for the current host are most
            #   likely the relevant ones. Keep everything else alphabetical.
            host_priority = 0 if host_name in hosts else 1
            return host_priority, label.casefold()

        return sorted(loaders_by_name.items(), key=loader_sort_key)

    def _build_loader_enum_items(
        self,
        representation_name: Optional[str] = None,
        extensions: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        """Build sorted loader enum items filtered by representation."""
        loader_items = [
            {
                "value": loader_name,
                "label": loader.label or loader_name,
            }
            for loader_name, loader in self._iter_sorted_loaders()
            if _is_loader_compatible_with_representation(
                loader, representation_name, extensions
            )
        ]
        if not loader_items:
            # EnumDef requires at least one item. An empty loader list usually
            #   means the host has no matching loader plugins.
            loader_items.append(
                {"label": "<No loaders>", "value": None}
            )
        return loader_items

    def get_load_plugin_options(self, options=None):
        """Unified attribute definitions for load placeholder.

        Common function for placeholder plugins used for loading of
        representations. Use it in 'get_placeholder_options'.

        Args:
            options (Dict[str, Any]): Already available options which are used
                as defaults for attributes.

        Returns:
            List[AbstractAttrDef]: Attribute definitions common for load
                plugins.
        """

        loaders_by_name = self.builder.get_loaders_by_name()
        options = options or {}

        # Get product base types from all loaders excluding "*"
        product_base_types = set()
        for loader in loaders_by_name.values():
            l_product_base_types = loader.product_base_types
            if l_product_base_types is None:
                l_product_base_types = loader.product_types
            if l_product_base_types:
                product_base_types.update(l_product_base_types)
        product_base_types.discard("*")

        # Sort for readability
        product_base_types = list(sorted(product_base_types))
        if not product_base_types:
            product_base_types.append("<No product base types>")

        builder_type_enum_items = [
            {"label": "Current folder", "value": "context_folder"},
            {"label": "Linked folders", "value": "linked_folders"},
            {"label": "All folders", "value": "all_folders"},
        ]

        link_types = self.builder.get_link_types()

        # Filter link types for folder to folder links
        link_types_enum_items = [
            {"label": link_type["name"], "value": link_type["linkType"]}
            for link_type in link_types
            if (
                link_type["inputType"] == "folder"
                and link_type["outputType"] == "folder"
            )
        ]

        if not link_types_enum_items:
            link_types_enum_items.append(
                {"label": "<No link types>", "value": None}
            )

        build_type_label = "Folder Builder Type"
        build_type_help = (
            "Folder Builder Type\n"
            "\nBuilder type describe what template loader will look"
            " for."
            "\nCurrent Folder: Template loader will look for products"
            " of current context folder (Folder /assets/bob will"
            " find asset)"
            "\nAll folders: All folders matching the regex will be"
            " used."
        )

        product_base_type = _get_product_base_type(options)

        effective_product_base_type = product_base_type
        if (
            effective_product_base_type is None
            and product_base_types != ["<No product base types>"]
        ):
            effective_product_base_type = product_base_types[0]

        effective_link_type = options.get("link_type")
        if effective_link_type is None and link_types_enum_items:
            effective_link_type = link_types_enum_items[0]["value"]

        selected_repre = options.get("representation") or ""
        initial_data = {
            "builder_type": options.get("builder_type") or "context_folder",
            "link_type": effective_link_type,
            "product_base_type": effective_product_base_type,
            "representation": selected_repre,
            "version": options.get("version", "latest"),
            "folder_path": options.get("folder_path") or "",
            "product_name": options.get("product_name") or "",
        }
        enum_items = self.get_load_placeholder_enum_items(initial_data)

        selected_loader = options.get("loader")
        if not selected_loader and enum_items["loader"]:
            selected_loader = enum_items["loader"][0].get("value")
        loader_args_items, selected_loader_args = (
            self._resolve_loader_args_enum_items(
                selected_loader,
                existing_value=options.get("loader_args") or "",
            )
        )
        has_loader_args = any(
            item.get("value") not in (None, "") for item in loader_args_items
        )

        return [
            attribute_definitions.UISeparatorDef(),
            attribute_definitions.UILabelDef("**What to load**"),

            attribute_definitions.EnumDef(
                "builder_type",
                label=build_type_label,
                default=options.get("builder_type"),
                items=builder_type_enum_items,
                tooltip=build_type_help
            ),
            attribute_definitions.EnumDef(
                "link_type",
                label="Link Type",
                default=options.get("link_type"),
                items=link_types_enum_items,
                tooltip=(
                    "Link Type\n"
                    "\nDefines what type of link will be used to"
                    " link the product to the current folder."
                )
            ),
            attribute_definitions.EnumDef(
                "product_base_type",
                label="Product base type",
                default=product_base_type,
                items=product_base_types
            ),
            attribute_definitions.EnumDef(
                "representation",
                label="Representation name",
                default=selected_repre,
                items=enum_items["representation"],
            ),
            attribute_definitions.EnumDef(
                "version",
                label="Version",
                default=options.get("version", "latest"),
                items=[
                    {"label": "Latest", "value": "latest"},
                    {"label": "Hero", "value": "hero"},
                ],
                tooltip=(
                    "Version"
                    "\nDefines which version of the matching product will"
                    " be loaded."
                    "\nLatest: Loads the latest (last) standard version."
                    "\nHero: Loads the hero version. Products without a"
                    " hero version, or without the requested representation"
                    " in the hero version, are skipped."
                )
            ),
            attribute_definitions.UISeparatorDef(),
            attribute_definitions.UILabelDef("**How to load**"),
            attribute_definitions.EnumDef(
                "loader",
                label="Loader",
                default=options.get("loader"),
                items=enum_items["loader"],
                tooltip=(
                    "Loader"
                    "\nDefines what AYON loader will be used to"
                    " load assets."
                    "\nUseable loader depends on current host's loader list."
                    "\nField is case sensitive."
                )
            ),
            attribute_definitions.EnumDef(
                "loader_args",
                label="Loader Arguments",
                default=selected_loader_args,
                items=loader_args_items,
                enabled=has_loader_args,
                tooltip=(
                    "Loader Arguments\n"
                    "\nDefines loader-specific arguments used to load"
                    " assets."
                    "\nAvailable options come from the selected Loader and"
                    " are disabled when the loader has none."
                )
            ),
            attribute_definitions.NumberDef(
                "order",
                label="Order",
                default=options.get("order") or 0,
                decimals=0,
                minimum=0,
                maximum=999,
                tooltip=(
                    "Order"
                    "\nOrder defines asset loading priority (0 to 999)"
                    "\nPriority rule is : \"lowest is first to load\"."
                )
            ),
            attribute_definitions.UISeparatorDef(),
            attribute_definitions.UILabelDef("**Filters** (optional)"),
            attribute_definitions.TextDef(
                "folder_path",
                label="Folder path",
                default=options.get("folder_path"),
                placeholder="regex filtering by folder path",
                tooltip=(
                    "Filtering assets by matching"
                    " field regex to folder path"
                )
            ),
            attribute_definitions.TextDef(
                "product_name",
                label="Product name",
                default=options.get("product_name"),
                placeholder="regex filtering by product name",
                tooltip=(
                    "Filtering assets by matching"
                    " field regex to product name"
                )
            ),
        ]

    def parse_loader_args(self, loader_args):
        """Helper function to parse string of loader arguments.

        Empty dictionary is returned if conversion fails.

        Args:
            loader_args (str): Loader args filled by user.

        Returns:
            Dict[str, Any]: Parsed arguments used as dictionary.
        """

        if not loader_args:
            return {}

        if isinstance(loader_args, dict):
            return dict(loader_args)

        try:
            parsed_args = ast.literal_eval(loader_args)
            if isinstance(parsed_args, dict):
                return parsed_args

        except Exception as err:
            self.log.warning(
                "Error while parsing loader arguments '{}'.\n{}: {}\n\n"
                "Continuing with default arguments. . .".format(
                    loader_args, err.__class__.__name__, err)
            )

        return {}

    def _get_version_entities(self, project_name, product_ids, placeholder):
        """Query version entities of products based on load options.

        This function is directly connected to options defined in
        'get_load_plugin_options'. The 'version' option decides which
        version is queried for each product:

        - 'latest' (default): The last standard version of each product.
            Products without any standard version are skipped.
        - 'hero': The hero version of each product. Products without a
            hero version are skipped.

        Args:
            project_name (str): Name of the project.
            product_ids (Iterable[str]): Product ids to query versions for.
            placeholder (PlaceholderItem): Item which should be populated.

        Returns:
            List[Dict[str, Any]]: Version documents matching the version
                option of the placeholder.
        """
        product_ids = set(product_ids)
        version_entities = []
        version_mode = placeholder.data.get("version")
        if version_mode == "hero":
            version_entities.extend(
                ayon_api.get_hero_versions(
                    project_name,
                    product_ids=product_ids,
                    fields={"id", "version", "productId"},
            ))

        else:
            version_entities.extend(
                version_entity
                for version_entity in get_last_versions(
                    project_name,
                    product_ids,
                    fields={"id", "version", "productId"},
                ).values()
                # Version may be none if a product has no versions
                if version_entity is not None
            )

        return version_entities

    def _get_load_folder_entities(self, placeholder_data):
        """Return folder entities matching 'builder_type' of load options."""
        project_name = self.builder.project_name
        builder_type = placeholder_data.get("builder_type")
        folder_path_regex = placeholder_data.get("folder_path", "")

        if builder_type == "all_folders":
            return list(get_folders(
                project_name,
                folder_path_regex=folder_path_regex,
                fields={"id", "path"}
            ))

        if builder_type == "context_folder":
            folder_entity = self.builder.current_folder_entity
            if not folder_entity:
                return []
            return [folder_entity]

        if builder_type == "linked_folders":
            if not isinstance(self.builder, AbstractTemplateBuilder):
                return []
            # link type from placeholder data or default to "template"
            link_type = placeholder_data.get("link_type", "template")
            return list(self.builder.get_linked_folder_entities(
                link_type=link_type,
                folder_path_regex=folder_path_regex
            ))

        return []

    def _validate_load_option_regexes(self, placeholder_data):
        """Validate regex filters before querying the server."""
        errors = []
        for key, label in (
            ("folder_path", "Folder path"),
            ("product_name", "Product name"),
        ):
            value = placeholder_data.get(key)
            if not value:
                continue
            try:
                re.compile(value)
            except re.error as exc:
                errors.append(
                    "Invalid {} filter '{}': {}".format(label, value, exc)
                )
        if errors:
            raise ValueError("\n".join(errors))

    def _query_load_options(
        self,
        placeholder_data,
        filter_representation_name=True,
        filter_product_name=True,
        placeholder=None,
        representation_fields=None,
    ):
        """Query folder/product/version/repre entities for load options."""
        self._validate_load_option_regexes(placeholder_data)

        project_name = self.builder.project_name

        product_base_type = placeholder_data.get("product_base_type")
        if product_base_type is None:
            product_base_type = placeholder_data.get("product_type")
            if product_base_type is None:
                product_base_type = placeholder_data["family"]

        folder_entities_by_id = {
            folder_entity["id"]: folder_entity
            for folder_entity in self._get_load_folder_entities(
                placeholder_data
            )
        }
        if not folder_entities_by_id:
            return _LoadQueryResult()

        filter_key = "product_base_types"
        if ayon_api.get_server_version_tuple() < (1, 14, 0):
            filter_key = "product_types"
        filter_kwargs = {
            filter_key: {product_base_type},
        }

        product_name_regex = None
        if filter_product_name:
            product_name_regex_value = placeholder_data.get("product_name")
            if product_name_regex_value:
                product_name_regex = re.compile(product_name_regex_value)

        product_entities_by_id = {
            product_entity["id"]: product_entity
            for product_entity in get_products(
                project_name,
                folder_ids=set(folder_entities_by_id),
                **filter_kwargs,
                fields={"id", "name", "folderId"}
            )
            if (
                product_name_regex is None
                or product_name_regex.match(product_entity["name"])
            )
        }
        if not product_entities_by_id:
            return _LoadQueryResult(
                folder_entities_by_id=folder_entities_by_id
            )

        if placeholder is None:
            placeholder = PlaceholderItem("", placeholder_data, self)

        version_entities_by_id = {
            version_entity["id"]: version_entity
            for version_entity in self._get_version_entities(
                project_name,
                set(product_entities_by_id),
                placeholder
            )
        }
        if not version_entities_by_id:
            return _LoadQueryResult(
                folder_entities_by_id=folder_entities_by_id,
                product_entities_by_id=product_entities_by_id,
            )

        representation_names = None
        if filter_representation_name:
            representation_name = placeholder_data.get("representation")
            if representation_name:
                representation_names = [representation_name]

        repre_kwargs = {}
        if representation_fields is not None:
            repre_kwargs["fields"] = representation_fields

        representation_entities = list(get_representations(
            project_name,
            representation_names=representation_names,
            version_ids=set(version_entities_by_id),
            **repre_kwargs,
        ))
        return _LoadQueryResult(
            folder_entities_by_id=folder_entities_by_id,
            product_entities_by_id=product_entities_by_id,
            version_entities_by_id=version_entities_by_id,
            representation_entities=representation_entities,
        )

    def _get_representations(self, placeholder):
        """Prepared query of representations based on load options.

        This function is directly connected to options defined in
        'get_load_plugin_options'.

        Note:
            The default implementation returns representations of the
                versions resolved by '_get_version_entities', based on the
                'version' option. Host integrations may override this
                method and return representations of multiple versions of
                a product. The final version selection is then done by
                '_reduce_last_version_repre_entities'.

        Args:
            placeholder (PlaceholderItem): Item which should be populated.

        Returns:
            List[Dict[str, Any]]: Representation documents matching filters
                from placeholder data.
        """

        # An OpenPype placeholder loaded in AYON
        if "asset" in placeholder.data:
            return []

        return self._query_load_options(
            placeholder.data, placeholder=placeholder
        ).representation_entities

    def get_load_placeholder_preview(
        self, placeholder_data, query_result=None
    ):
        """Products that would be loaded with current load options.

        Use it in 'get_placeholder_preview'. Default implementation of
        'PlaceholderPlugin.get_placeholder_preview' calls it automatically.

        Args:
            placeholder_data (dict[str, Any]): Placeholder options.
            query_result (Optional[_LoadQueryResult]): Pre-fetched unfiltered
                query result to reuse instead of querying again.

        Returns:
            PlaceholderPreview: Products matching the options.

        """
        if "asset" in placeholder_data:
            return PlaceholderPreview(
                title="Legacy placeholder",
                hint=(
                    "Placeholder was created in OpenPype and can't be"
                    " populated in AYON. Create a new placeholder to"
                    " replace it."
                ),
                is_error=True,
            )

        product_base_type = _get_product_base_type(placeholder_data)
        if not product_base_type:
            return PlaceholderPreview(
                title="Nothing to load",
                hint=(
                    "Fill in 'Product base type' to see which products"
                    " would be loaded."
                ),
            )

        if (
            placeholder_data.get("builder_type") == "all_folders"
            and not placeholder_data.get("folder_path")
        ):
            return PlaceholderPreview(
                title="Filter folders for preview",
                hint=(
                    "Enter a folder path filter to preview what would be"
                    " loaded from all folders. Unfiltered all-folders"
                    " previews can query the whole project."
                ),
            )

        try:
            if query_result is not None:
                self._validate_load_option_regexes(placeholder_data)
                result = _filter_load_query_result(
                    query_result, placeholder_data
                )
            else:
                result = self._query_load_options(
                    placeholder_data,
                    representation_fields=_LOAD_PREVIEW_REPRE_FIELDS,
                )
        except Exception as exc:
            return PlaceholderPreview(
                title="Preview failed",
                hint=str(exc),
                is_error=True,
            )

        items = []
        for repre_entity in result.representation_entities:
            version_entity = result.version_entities_by_id.get(
                repre_entity["versionId"]
            )
            if version_entity is None:
                continue
            product_entity = result.product_entities_by_id.get(
                version_entity.get("productId")
            )
            if product_entity is None:
                continue
            folder_entity = result.folder_entities_by_id.get(
                product_entity["folderId"]
            )
            folder_path = "<unknown>"
            if folder_entity is not None:
                folder_path = folder_entity.get("path") or folder_path

            version = version_entity.get("version")
            if version is None:
                version_label = "v???"
            elif version < 0:
                # Hero versions have negative version numbers
                version_label = "HERO"
            else:
                version_label = "v{:0>3}".format(version)

            items.append(PlaceholderPreviewItem(
                label="{}/{}".format(folder_path, product_entity["name"]),
                detail="{} - {}".format(version_label, repre_entity["name"]),
            ))

        items.sort(key=lambda item: (item.label, item.detail or ""))

        hint = None
        loader_name = placeholder_data.get("loader")
        if not loader_name:
            hint = "No loader is selected, nothing will be loaded."
        elif loader_name not in self.builder.get_loaders_by_name():
            hint = "Loader '{}' is not available in this host.".format(
                loader_name
            )

        if not items:
            return PlaceholderPreview(
                title="Nothing to load",
                hint=hint or (
                    "No representations match the filled in options in the"
                    " current context."
                ),
                is_error=bool(hint),
            )

        max_items = 30
        hidden_items_count = max(0, len(items) - max_items)
        return PlaceholderPreview(
            title="Would load {} representation{}".format(
                len(items), "" if len(items) == 1 else "s"
            ),
            items=items[:max_items],
            hint=hint,
            is_error=bool(hint),
            hidden_items_count=hidden_items_count,
        )

    def _get_folder_path_completions(self, placeholder_data):
        """Return sorted folder paths available for current builder type."""
        try:
            folders = self._get_load_folder_entities(
                dict(placeholder_data, folder_path="")
            )
        except Exception:
            self.log.debug(
                "Failed to collect folder path completions.", exc_info=True
            )
            return []
        return sorted({
            folder["path"] for folder in folders if folder.get("path")
        })

    def get_load_placeholder_completions(
        self, placeholder_data, query_result=None
    ):
        """Return completion suggestions by option key for load options."""
        output = {}
        if (
            query_result is not None
            and not placeholder_data.get("folder_path")
        ):
            folder_paths = sorted({
                folder["path"]
                for folder in query_result.folder_entities_by_id.values()
                if folder.get("path")
            })
        else:
            folder_paths = self._get_folder_path_completions(placeholder_data)
        if folder_paths:
            output["folder_path"] = folder_paths

        product_base_type = _get_product_base_type(placeholder_data)
        if not product_base_type:
            return output

        if (
            placeholder_data.get("builder_type") == "all_folders"
            and not placeholder_data.get("folder_path")
        ):
            # Avoid querying the whole project for suggestions.
            return output

        if query_result is not None:
            result = query_result
        else:
            try:
                result = self._query_load_options(
                    placeholder_data,
                    filter_representation_name=False,
                    filter_product_name=False,
                    representation_fields=_LOAD_PREVIEW_REPRE_FIELDS,
                )
            except Exception:
                self.log.debug(
                    "Failed to collect placeholder completions.", exc_info=True
                )
                return output

        output["representation"] = sorted({
            repre_entity["name"]
            for repre_entity in result.representation_entities
        })
        output["product_name"] = sorted({
            product_entity["name"]
            for product_entity in result.product_entities_by_id.values()
        })
        return output

    def _query_representation_extensions(
        self, placeholder_data: dict[str, Any], query_result=None
    ) -> dict[str, set[str]]:
        """Query extensions grouped by representation name for load options."""
        if not _get_product_base_type(placeholder_data):
            return {}

        if query_result is not None:
            result = query_result
        else:
            try:
                result = self._query_load_options(
                    placeholder_data,
                    filter_representation_name=False,
                    filter_product_name=False,
                    representation_fields=_LOAD_PREVIEW_REPRE_FIELDS,
                )
            except Exception:
                self.log.debug(
                    "Failed to query representation extensions.", exc_info=True
                )
                return {}

        exts_by_repre: dict[str, set[str]] = {}
        for repre_entity in result.representation_entities:
            name = repre_entity.get("name")
            if not name:
                continue
            exts = exts_by_repre.setdefault(name, set())
            ext = _get_representation_extension(repre_entity)
            if ext:
                exts.add(ext)
        return exts_by_repre

    def _get_folder_repre_groups(
        self,
        folder_ids: set[str],
        cache_suffix: Any,
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Collect and cache ``(product_base_type, repre)`` stats."""
        if not folder_ids:
            return {}
        project_name = self.builder.project_name
        cache_key = (
            "_load_preset_repre_groups",
            project_name,
            cache_suffix,
        )
        cached = self.builder.get_shared_data(cache_key)
        if cached is not None:
            return cached

        product_type_field = (
            "productType"
            if ayon_api.get_server_version_tuple() < (1, 14, 0)
            else "productBaseType"
        )
        try:
            products = list(get_products(
                project_name,
                folder_ids=folder_ids,
                fields={"id", "name", product_type_field},
            ))
            if not products:
                self.builder.set_shared_data(cache_key, {})
                return {}

            product_by_id = {p["id"]: p for p in products}
            versions_by_product = get_last_versions(
                project_name,
                set(product_by_id),
                fields={"id", "productId"},
            )
            version_by_id = {
                v["id"]: v
                for v in versions_by_product.values()
                if v is not None
            }
            if not version_by_id:
                self.builder.set_shared_data(cache_key, {})
                return {}

            repre_entities = list(get_representations(
                project_name,
                version_ids=set(version_by_id),
                fields=_LOAD_PREVIEW_REPRE_FIELDS,
            ))
        except Exception:
            self.log.debug(
                "Failed to collect load placeholder presets.", exc_info=True
            )
            return {}

        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        for repre_entity in repre_entities:
            repre_name = repre_entity.get("name")
            version = version_by_id.get(repre_entity.get("versionId"))
            product = (
                product_by_id.get(version.get("productId"))
                if version
                else None
            )
            if not repre_name or not product:
                continue
            product_base_type = (
                product.get(product_type_field)
                or product.get("productBaseType")
                or product.get("productType")
            )
            if not product_base_type:
                continue
            entry = grouped.setdefault(
                (product_base_type, repre_name),
                {"exts": set(), "product_ids": set()},
            )
            entry["product_ids"].add(product["id"])
            ext = _get_representation_extension(repre_entity)
            if ext:
                entry["exts"].add(ext)

        self.builder.set_shared_data(cache_key, grouped)
        return grouped

    def _get_current_folder_repre_groups(
        self,
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Collect and cache current folder ``(product_base_type, repre)``."""
        folder_entity = self.builder.current_folder_entity
        if not folder_entity:
            return {}
        return self._get_folder_repre_groups(
            {folder_entity["id"]}, folder_entity["id"]
        )

    def _get_folder_link_types(self) -> list[dict[str, Any]]:
        """Return folder-to-folder link types, or [] when unavailable."""
        try:
            link_types = self.builder.get_link_types() or []
        except Exception:
            self.log.debug("Failed to query link types.", exc_info=True)
            return []
        return [
            link_type
            for link_type in link_types
            if (
                link_type.get("inputType") == "folder"
                and link_type.get("outputType") == "folder"
            )
        ]

    def _get_linked_folder_ids_for_type(
        self, folder_id: str, link_type_value: str
    ) -> set[str]:
        """Collect and cache linked input folder ids for one link type."""
        project_name = self.builder.project_name
        cache_key = ("_load_preset_linked_ids", project_name, folder_id,
                     link_type_value)
        cached = self.builder.get_shared_data(cache_key)
        if cached is not None:
            return cached

        try:
            links = get_folder_links(
                project_name,
                folder_id,
                link_types=[link_type_value],
                link_direction="in",
            )
        except Exception:
            self.log.debug(
                "Failed to query linked folders for preset discovery.",
                exc_info=True,
            )
            return set()

        folder_ids = {
            link["entityId"]
            for link in (links or ())
            if link.get("entityType") == "folder" and link.get("entityId")
        }
        self.builder.set_shared_data(cache_key, folder_ids)
        return folder_ids

    def _presets_from_repre_groups(
        self,
        grouped: dict[tuple[str, str], dict[str, Any]],
        sorted_loaders: list[tuple[str, Any]],
        builder_type: str,
        group: str,
        link_type: Optional[str] = None,
        description_suffix: str = "",
    ) -> list[PlaceholderPreset]:
        by_pbt: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for (product_base_type, repre_name), entry in sorted(grouped.items()):
            by_pbt.setdefault(product_base_type, []).append(
                (repre_name, entry)
            )

        presets: list[PlaceholderPreset] = []
        for product_base_type in sorted(by_pbt):
            best = None
            for repre_name, entry in by_pbt[product_base_type]:
                chosen = next(
                    (
                        (loader_idx, name, loader)
                        for loader_idx, (name, loader) in enumerate(
                            sorted_loaders
                        )
                        if _is_loader_compatible_with_product_base_type(
                            loader, product_base_type
                        )
                        and _is_loader_compatible_with_representation(
                            loader, repre_name, entry["exts"]
                        )
                    ),
                    None,
                )
                if chosen is None:
                    continue
                loader_idx, loader_name, loader = chosen
                candidate = (
                    loader_idx,
                    -len(entry["product_ids"]),
                    repre_name,
                    entry,
                    loader_name,
                    loader,
                )
                if best is None or candidate[:3] < best[:3]:
                    best = candidate
            if best is None:
                continue
            _idx, _neg_count, repre_name, entry, loader_name, loader = best
            loader_label = getattr(loader, "label", None) or loader_name
            count = len(entry["product_ids"])
            suffix = "" if count == 1 else "s"
            data: dict[str, Any] = {
                "builder_type": builder_type,
                "product_base_type": product_base_type,
                "representation": repre_name,
                "version": "latest",
                "loader": loader_name,
                "folder_path": "",
                "product_name": "",
            }
            if link_type is not None:
                data["link_type"] = link_type
            presets.append(PlaceholderPreset(
                label=f"{product_base_type} ({repre_name})",
                description=(
                    f"{loader_label} \u00b7 {count} product{suffix}"
                    f"{description_suffix}"
                ),
                group=group,
                data=data,
            ))
        return presets

    def get_load_placeholder_presets(self) -> list[PlaceholderPreset]:
        """Suggest load presets from current and linked folder products."""
        folder_entity = self.builder.current_folder_entity
        if not folder_entity:
            return []

        current_grouped = self._get_current_folder_repre_groups()
        linked_entries = []
        folder_id = folder_entity["id"]
        for link_type in self._get_folder_link_types():
            link_value = link_type.get("linkType")
            if not link_value:
                continue
            link_label = link_type.get("name") or link_value
            linked_ids = self._get_linked_folder_ids_for_type(
                folder_id, link_value
            )
            if not linked_ids:
                continue
            linked_grouped = self._get_folder_repre_groups(
                linked_ids, ("linked", link_value, tuple(sorted(linked_ids)))
            )
            if linked_grouped:
                linked_entries.append((link_value, link_label, linked_grouped))

        if not current_grouped and not linked_entries:
            return []

        sorted_loaders = self._iter_sorted_loaders()
        presets = self._presets_from_repre_groups(
            current_grouped,
            sorted_loaders,
            builder_type="context_folder",
            group="Current folder",
        )
        for link_value, link_label, linked_grouped in linked_entries:
            presets.extend(self._presets_from_repre_groups(
                linked_grouped,
                sorted_loaders,
                builder_type="linked_folders",
                group=f"Linked folders ({link_label})",
                link_type=link_value,
                description_suffix=f" \u00b7 Linked ({link_label})",
            ))
        return presets

    def get_load_default_presets(self) -> list[PlaceholderPreset]:
        """Return default load presets from loaders registered in the host."""
        sorted_loaders = self._iter_sorted_loaders()
        if not sorted_loaders:
            return []

        product_base_types: set[str] = set()
        for _name, loader in sorted_loaders:
            raw_types = getattr(loader, "product_base_types", None)
            if raw_types is None:
                raw_types = getattr(loader, "product_types", None)
            if raw_types:
                product_base_types.update(raw_types)
        product_base_types.discard("*")
        allowed = self.default_preset_product_base_types
        if allowed is not None:
            product_base_types &= set(allowed)

        presets: list[PlaceholderPreset] = []
        for pbt in sorted(product_base_types):
            chosen = next(
                (
                    (name, loader)
                    for name, loader in sorted_loaders
                    if _is_loader_compatible_with_product_base_type(
                        loader, pbt
                    )
                ),
                None,
            )
            if chosen is None:
                continue
            loader_name, loader = chosen
            loader_label = getattr(loader, "label", None) or loader_name
            presets.append(
                PlaceholderPreset(
                label=f"{pbt} (Current folder)",
                description=f"{loader_label} \u00b7 Host default",
                group="Default",
                data={
                    "builder_type": "context_folder",
                    "product_base_type": pbt,
                    "representation": "",
                    "version": "latest",
                    "loader": loader_name,
                    "folder_path": "",
                    "product_name": "",
                },
            ))
        return presets

    def get_load_placeholder_enum_items(
        self,
        placeholder_data: dict[str, Any],
        query_result=None,
        reset_invalid_representation: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
        """Synchronize ``representation`` and ``loader`` dropdown items."""
        exts_by_repre = self._query_representation_extensions(
            placeholder_data, query_result=query_result
        )
        repre_items: list[dict[str, Any]] = [{"label": "<Any>", "value": ""}]
        for name in sorted(exts_by_repre):
            exts = sorted(exts_by_repre[name])
            label = (
                f"{name} ({', '.join(exts)})"
                if exts and exts != [name.lower()]
                else name
            )
            repre_items.append({"label": label, "value": name})

        selected = placeholder_data.get("representation") or ""
        if reset_invalid_representation:
            effective_repre = (
                selected if selected and selected in exts_by_repre else ""
            )
        else:
            effective_repre = selected
            if selected and selected not in exts_by_repre:
                repre_items.append({"label": selected, "value": selected})

        loader_items = self._build_loader_enum_items(
            representation_name=effective_repre,
            extensions=exts_by_repre.get(effective_repre),
        )
        return {"representation": repre_items, "loader": loader_items}

    def get_load_placeholder_dynamic_data(
        self,
        placeholder_data: dict[str, Any],
        reset_invalid_representation: bool = False,
    ) -> tuple[
        dict[str, list[str]],
        dict[str, list[dict[str, Any]]],
        PlaceholderPreview,
    ]:
        """Collect completions, enum items, and preview in one query."""
        unfiltered_all = (
            placeholder_data.get("builder_type") == "all_folders"
            and not placeholder_data.get("folder_path")
        )
        if not _get_product_base_type(placeholder_data) or unfiltered_all:
            enum_items = self.get_load_placeholder_enum_items(
                placeholder_data,
                reset_invalid_representation=reset_invalid_representation,
            )
            effective_data = self._with_reset_repre_if_invalid(
                placeholder_data, enum_items, reset_invalid_representation
            )
            return (
                self.get_load_placeholder_completions(placeholder_data),
                enum_items,
                self.get_load_placeholder_preview(effective_data),
            )

        query_result = None
        query_error: Optional[Exception] = None
        try:
            query_result = self._query_load_options(
                placeholder_data,
                filter_representation_name=False,
                filter_product_name=False,
                representation_fields=_LOAD_PREVIEW_REPRE_FIELDS,
            )
        except Exception as exc:
            query_error = exc
            self.log.debug(
                "Failed to query load placeholder dynamic data.",
                exc_info=True,
            )

        completions = self.get_load_placeholder_completions(
            placeholder_data, query_result=query_result
        )
        enum_items = self.get_load_placeholder_enum_items(
            placeholder_data,
            query_result=query_result,
            reset_invalid_representation=reset_invalid_representation,
        )
        effective_data = self._with_reset_repre_if_invalid(
            placeholder_data, enum_items, reset_invalid_representation
        )
        if query_error is not None and "asset" not in placeholder_data:
            preview = PlaceholderPreview(
                title="Preview failed",
                hint=str(query_error),
                is_error=True,
            )
        else:
            preview = self.get_load_placeholder_preview(
                effective_data, query_result=query_result
            )
        return completions, enum_items, preview

    @staticmethod
    def _with_reset_repre_if_invalid(
        placeholder_data: dict[str, Any],
        enum_items: dict[str, list[dict[str, Any]]],
        reset_invalid_representation: bool,
    ) -> dict[str, Any]:
        if not reset_invalid_representation:
            return placeholder_data
        current_repre = placeholder_data.get("representation") or ""
        if not current_repre:
            return placeholder_data
        valid_repres = {
            item["value"]
            for item in enum_items.get("representation", ())
            if item.get("value")
        }
        if current_repre not in valid_repres:
            return dict(placeholder_data, representation="")
        return placeholder_data

    def _resolve_loader_args_enum_items(
        self,
        loader_name: Optional[str],
        existing_value: Any = "",
    ) -> tuple[list[dict[str, Any]], str]:
        """Build loader_args items and normalize an existing selection."""
        option_defs: list[attribute_definitions.AbstractAttrDef] = []
        if loader_name:
            loader = self.builder.get_loaders_by_name().get(loader_name)
            if loader is not None:
                option_defs = _get_loader_option_defs(loader)
        items = _build_loader_args_items_from_defs(option_defs)

        existing_str = (
            repr(existing_value)
            if isinstance(existing_value, dict)
            else (existing_value or "")
        )
        if not existing_str:
            return items, ""

        parsed_existing = self.parse_loader_args(existing_str)
        if parsed_existing:
            for item in items:
                val = item.get("value")
                if val and self.parse_loader_args(val) == parsed_existing:
                    return items, val
        if any(item.get("value") == existing_str for item in items):
            return items, existing_str
        items.append({"label": existing_str, "value": existing_str})
        return items, existing_str

    def get_load_placeholder_loader_args_items(
        self,
        placeholder_data: dict[str, Any],
        preserve_existing: bool = False,
    ) -> list[dict[str, Any]]:
        """Return loader_args enum items for the selected loader."""
        existing = (
            placeholder_data.get("loader_args") or ""
            if preserve_existing
            else ""
        )
        items, _ = self._resolve_loader_args_enum_items(
            placeholder_data.get("loader"),
            existing_value=existing,
        )
        return items

    def _before_placeholder_load(self, placeholder):
        """Can be overridden. It's called before placeholder representations
        are loaded.
        """

        pass

    def _before_repre_load(self, placeholder, representation):
        """Can be overridden. It's called before representation is loaded."""

        pass

    def _reduce_last_version_repre_entities(
        self, repre_contexts, version_mode="latest"
    ):
        """Reduce representation contexts to a single version per product.

        The version kept for each product is driven by 'version_mode':

        - 'latest': The highest standard version of the product.
        - 'hero': The hero version of the product. Hero versions have
            negative version numbers, so they are selected by using the
            lowest version number. Products without a hero version, or
            without the requested representation in the hero version, are
            skipped.

        Args:
            repre_contexts (Iterable[Dict[str, Any]]): Representation
                contexts to reduce.
            version_mode (str): Version mode, 'latest' or 'hero'. Any value
                other than 'hero' is treated as 'latest'.

        Returns:
            List[Dict[str, Any]]: Reduced representation contexts.
        """

        version_mapping_by_product_id = {}
        for repre_context in repre_contexts:
            product_id = repre_context["product"]["id"]
            version = repre_context["version"]["version"]
            version_mapping = version_mapping_by_product_id.setdefault(
                product_id, {}
            )
            version_mapping.setdefault(version, []).append(repre_context)

        output = []
        for version_mapping in version_mapping_by_product_id.values():
            if version_mode == "hero":
                # Hero versions have negative version numbers
                selected_version = min(version_mapping.keys())
            else:
                selected_version = max(version_mapping.keys())
            output.extend(version_mapping[selected_version])
        return output

    def populate_load_placeholder(self, placeholder, ignore_repre_ids=None):
        """Load placeholder is going to load matching representations.

        Note:
            Ignore repre ids is to avoid loading the same representation again
            on load. But the representation can be loaded with different loader
            and there could be published new version of matching product for
            the representation. We should maybe expect containers.

            Also import loaders don't have containers at all...

        Args:
            placeholder (PlaceholderItem): Placeholder item with information
                about requested representations.
            ignore_repre_ids (Iterable[Union[str, ObjectId]]): Representation
                ids that should be skipped.
        """

        if ignore_repre_ids is None:
            ignore_repre_ids = set()

        # TODO check loader existence
        loader_name = placeholder.data["loader"]
        loader_args = self.parse_loader_args(placeholder.data["loader_args"])

        placeholder_representations = [
            repre_entity
            for repre_entity in self._get_representations(placeholder)
            if repre_entity["id"] not in ignore_repre_ids
        ]

        repre_load_contexts = get_representation_contexts(
            self.project_name, placeholder_representations
        )
        filtered_repre_contexts = self._reduce_last_version_repre_entities(
            repre_load_contexts.values(),
            placeholder.data.get("version", "latest"),
        )
        if not filtered_repre_contexts:
            self.log.info((
                "There's no representation for this placeholder: {}"
            ).format(placeholder.scene_identifier))
            if not placeholder.data.get("keep_placeholder", True):
                self.delete_placeholder(placeholder)
            return

        loaders_by_name = self.builder.get_loaders_by_name()
        self._before_placeholder_load(
            placeholder
        )

        failed = False
        for repre_load_context in filtered_repre_contexts:
            folder_path = repre_load_context["folder"]["path"]
            product_name = repre_load_context["product"]["name"]
            representation = repre_load_context["representation"]
            self._before_repre_load(
                placeholder, representation
            )
            self.log.info(
                "Loading {} from {} with loader {}\n"
                "Loader arguments used : {}".format(
                    product_name,
                    folder_path,
                    loader_name,
                    placeholder.data["loader_args"],
                )
            )
            try:
                container = load_with_repre_context(
                    loaders_by_name[loader_name],
                    repre_load_context,
                    options=loader_args
                )

            except Exception:
                repre_name = representation["name"]
                self.log.warning(
                    f"Placeholder {placeholder.scene_identifier}: Failed to"
                    f" load {folder_path} > {product_name} ('{repre_name}')"
                    f" with {loader_name}",
                    exc_info=True
                )
                self.load_failed(placeholder, representation)
                failed = True
            else:
                self.load_succeed(placeholder, container)

        # Run post placeholder process after load of all representations
        self.post_placeholder_process(placeholder, failed)

        if failed:
            self.log.info(
                "Placeholder cleanup skipped due to failed placeholder "
                f"population: {placeholder.scene_identifier}"
            )
            return
        if not placeholder.data.get("keep_placeholder", True):
            self.delete_placeholder(placeholder)

    def load_failed(self, placeholder, representation):
        if hasattr(placeholder, "load_failed"):
            placeholder.load_failed(representation)

    def load_succeed(self, placeholder, container):
        if hasattr(placeholder, "load_succeed"):
            placeholder.load_succeed(container)

    def post_placeholder_process(self, placeholder, failed):
        """Cleanup placeholder after load of its corresponding representations.

        Args:
            placeholder (PlaceholderItem): Item which was just used to load
                representation.
            failed (bool): Loading of representation failed.
        """

        pass

    def get_load_placeholder_label(self, placeholder_item):
        """Build a concise label from a load placeholder's options.

        Includes ``product_base_type``, the ``product_name`` filter when set
        (ignoring a catch-all ``.*``), and ``representation``.

        Args:
            placeholder_item (PlaceholderItem): Placeholder item to label.

        Returns:
            str: Formatted label, or empty string when no fields are set.

        """
        data = placeholder_item.data
        product_base_type = (
            data.get("product_base_type")
            or data.get("product_type")
            or data.get("family")
            or ""
        ).strip()
        product_name = (data.get("product_name") or "").strip()
        if product_name == ".*":
            product_name = ""
        representation = (data.get("representation") or "").strip()

        main_parts = [
            part for part in (product_base_type, product_name) if part
        ]
        main = " \u00b7 ".join(main_parts)
        if main and representation:
            return "{} ({})".format(main, representation)
        return main or representation

    def delete_placeholder(self, placeholder):
        """Called when all item population is done."""
        self.log.debug("Clean up of placeholder is not implemented.")


class PlaceholderCreateMixin(object):
    """Mixin prepared for creating placeholder plugins.

    Implementation prepares options for placeholders with
    'get_create_plugin_options'.

    For placeholder population is implemented 'populate_create_placeholder'.

    PlaceholderItem can have implemented methods:
    - 'create_failed' - called when creating of an instance failed
    - 'create_succeed' - called when creating of an instance succeeded
    """

    def get_create_plugin_options(self, options=None):
        """Unified attribute definitions for create placeholder.

        Common function for placeholder plugins used for creating of
        publishable instances. Use it with 'get_placeholder_options'.

        Args:
            options (Dict[str, Any]): Already available options which are used
                as defaults for attributes.

        Returns:
            List[AbstractAttrDef]: Attribute definitions common for create
                plugins.
        """

        creators_by_name = self.builder.get_creators_by_name()

        creator_items = [
            (creator_name, creator.label or creator_name)
            for creator_name, creator in creators_by_name.items()
        ]

        creator_items.sort(key=lambda i: i[1])
        options = options or {}
        return [
            attribute_definitions.UISeparatorDef(),
            attribute_definitions.UILabelDef("**What to create**"),

            attribute_definitions.EnumDef(
                "creator",
                label="Creator",
                default=options.get("creator"),
                items=creator_items,
                tooltip=(
                    "Creator"
                    "\nDefines what AYON creator will be used to"
                    " create publishable instance."
                    "\nUseable creator depends on current host's creator list."
                    "\nField is case sensitive."
                )
            ),
            attribute_definitions.TextDef(
                "create_variant",
                label="Variant",
                default=options.get("create_variant"),
                placeholder='Main',
                tooltip=(
                    "Creator"
                    "\nDefines variant name which will be use for "
                    "\ncompiling of product name."
                )
            ),
            attribute_definitions.BoolDef(
                "active",
                label="Active",
                default=options.get("active", True),
                tooltip=(
                    "Active"
                    "\nDefines whether the created instance will default to "
                    "active or not."
                )
            ),
            attribute_definitions.UISeparatorDef(),
            attribute_definitions.NumberDef(
                "order",
                label="Order",
                default=options.get("order") or 0,
                decimals=0,
                minimum=0,
                maximum=999,
                tooltip=(
                    "Order"
                    "\nOrder defines creating instance priority (0 to 999)"
                    "\nPriority rule is : \"lowest is first to load\"."
                )
            )
        ]

    def get_create_placeholder_label(self, placeholder_item):
        """Build a concise label from a create placeholder's options."""
        data = placeholder_item.data
        creator_name = (data.get("creator") or "").strip()
        variant = (data.get("create_variant") or "").strip()

        creator_label = creator_name
        if creator_name:
            creator = self.builder.get_creators_by_name().get(creator_name)
            if creator is not None and creator.label:
                creator_label = creator.label

        parts = [part for part in (creator_label, variant) if part]
        return " \u00b7 ".join(parts)

    def get_create_placeholder_preview(self, placeholder_data):
        """Preview publish instance created with current create options."""
        creator_name = placeholder_data.get("creator")
        if not creator_name:
            return PlaceholderPreview(
                title="Nothing to create",
                hint=(
                    "Fill in 'Creator' to see which publish instance would"
                    " be created."
                ),
            )

        creator_plugin = self.builder.get_creators_by_name().get(creator_name)
        if creator_plugin is None:
            return PlaceholderPreview(
                title="Preview failed",
                hint="Creator '{}' is not available in this host.".format(
                    creator_name
                ),
                is_error=True,
            )

        folder_entity = self.builder.current_folder_entity
        if not folder_entity:
            return PlaceholderPreview(
                title="Preview failed",
                hint="Current context does not have set folder.",
                is_error=True,
            )

        create_variant = placeholder_data.get("create_variant") or ""
        try:
            product_name = creator_plugin.get_product_name(
                self.builder.project_name,
                folder_entity,
                self.builder.current_task_entity,
                create_variant,
                self.builder.host_name,
            )
        except Exception as exc:
            return PlaceholderPreview(
                title="Preview failed",
                hint=str(exc),
                is_error=True,
            )

        state = "active"
        if not placeholder_data.get("active", True):
            state = "inactive"

        return PlaceholderPreview(
            title="Would create 1 publish instance",
            items=[PlaceholderPreviewItem(
                label="{}/{}".format(
                    folder_entity["path"], product_name
                ),
                detail="{} - {}".format(
                    creator_plugin.label or creator_name, state
                ),
            )],
        )

    def populate_create_placeholder(self, placeholder, pre_create_data=None):
        """Create placeholder is going to create matching publishabe instance.

        Args:
            placeholder (PlaceholderItem): Placeholder item with information
                about requested publishable instance.
            pre_create_data (dict): dictionary of configuration from Creator
                configuration in UI
        """
        creator_name = placeholder.data["creator"]
        create_variant = placeholder.data["create_variant"]
        active = placeholder.data.get("active")

        creator_plugin = self.builder.get_creators_by_name()[creator_name]

        # create product name
        context = self._builder.get_current_context()
        project_name = context["project_name"]
        folder_path = context["folder_path"]
        task_name = context["task_name"]
        host_name = self.builder.host_name

        folder_entity = get_folder_by_path(project_name, folder_path)
        if not folder_entity:
            raise ValueError("Current context does not have set folder")
        task_entity = get_task_by_name(
            project_name, folder_entity["id"], task_name
        )

        product_name = creator_plugin.get_product_name(
            project_name,
            folder_entity,
            task_entity,
            create_variant,
            host_name
        )

        creator_data = {
            "creator_name": creator_name,
            "create_variant": create_variant,
            "product_name": product_name,
            "creator_plugin": creator_plugin
        }

        self._before_instance_create(placeholder)

        # compile product name from variant
        try:
            creator_instance = self.builder.create_context.create(
                creator_plugin.identifier,
                create_variant,
                folder_entity,
                task_entity,
                pre_create_data=pre_create_data,
                active=active
            )

        # Bare except: some hosts (e.g. Houdini) raise custom exceptions
        # that do not inherit from `Exception`.
        except:  # noqa: E722
            self.log.warning(
                f"Placeholder {placeholder.scene_identifier}: Failed to"
                f" create '{product_name}' with {creator_name}",
                exc_info=True
            )
            failed = True
            self.create_failed(placeholder, creator_data)

        else:
            failed = False
            self.create_succeed(placeholder, creator_instance)

        self.post_placeholder_process(placeholder, failed)

        if failed:
            self.log.debug(
                "Placeholder cleanup skipped due to failed placeholder "
                "population."
            )
            return

        if not placeholder.data.get("keep_placeholder", True):
            self.delete_placeholder(placeholder)

    def create_failed(self, placeholder, creator_data):
        if hasattr(placeholder, "create_failed"):
            placeholder.create_failed(creator_data)

    def create_succeed(self, placeholder, creator_instance):
        if hasattr(placeholder, "create_succeed"):
            placeholder.create_succeed(creator_instance)

    def post_placeholder_process(self, placeholder, failed):
        """Cleanup placeholder after load of its corresponding representations.

        Args:
            placeholder (PlaceholderItem): Item which was just used to load
                representation.
            failed (bool): Loading of representation failed.
        """
        pass

    def delete_placeholder(self, placeholder):
        """Called when all item population is done."""
        self.log.debug("Clean up of placeholder is not implemented.")

    def _before_instance_create(self, placeholder):
        """Can be overridden. Is called before instance is created."""

        pass


class LoadPlaceholderItem(PlaceholderItem):
    """PlaceholderItem for plugin which is loading representations.

    Connected to 'PlaceholderLoadMixin'.
    """

    def __init__(self, *args, **kwargs):
        super(LoadPlaceholderItem, self).__init__(*args, **kwargs)
        self._failed_representations = []

    def get_errors(self):
        if not self._failed_representations:
            return []
        message = (
            "Failed to load {} representations using Loader {}"
        ).format(
            len(self._failed_representations),
            self.data["loader"]
        )
        return [message]

    def load_failed(self, representation):
        self._failed_representations.append(representation)


class CreatePlaceholderItem(PlaceholderItem):
    """PlaceholderItem for plugin which is creating publish instance.

    Connected to 'PlaceholderCreateMixin'.
    """

    def __init__(self, *args, **kwargs):
        super(CreatePlaceholderItem, self).__init__(*args, **kwargs)
        self._failed_created_publish_instances = []

    def get_errors(self):
        if not self._failed_created_publish_instances:
            return []
        message = (
            "Failed to create {} instance using Creator {}"
        ).format(
            len(self._failed_created_publish_instances),
            self.data["creator"]
        )
        return [message]

    def create_failed(self, creator_data):
        self._failed_created_publish_instances.append(creator_data)


def discover_workfile_build_plugins(*args, **kwargs):
    return discover(PlaceholderPlugin, *args, **kwargs)


def register_workfile_build_plugin(plugin: PlaceholderPlugin):
    register_plugin(PlaceholderPlugin, plugin)


def deregister_workfile_build_plugin(plugin: PlaceholderPlugin):
    deregister_plugin(PlaceholderPlugin, plugin)


def register_workfile_build_plugin_path(path: str):
    register_plugin_path(PlaceholderPlugin, path)


def deregister_workfile_build_plugin_path(path: str):
    deregister_plugin_path(PlaceholderPlugin, path)
