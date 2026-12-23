"""Controller for the Reviews widget.

Centralises all business logic and data fetching for the reviews UI.
"""

from __future__ import annotations

import collections
import json
import math
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Callable

import arrow
import ayon_api
from ayon_api.graphql_queries import projects_graphql_query
from ayon_core.ui.components.table_model import (
    BatchFetchRequest,
    FilterEntry,
    TableColumn,
)
from ayon_core.ui.components.table_filter import (
    EMPTY_VALUE_OPTIONS,
    HAS_VALUE,
    split_filter_text,
)
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.components.tree_model import TreeNode
from qtpy import QtCore

from ayon_core.lib import Logger
from ayon_core.tools.browser.abstract import (
    ActionItem,
    DefaultActionTrigger,
    LoadersGrouping,
    ProductGroupsInfo,
)
from ayon_core.tools.browser.columns import (
    BrowserColumnContext,
    BrowserColumnManager,
    BrowserColumnServices,
    BrowserFilter,
)
from ayon_core.tools.browser.control import BrowserController
from ayon_core.tools.browser.in_scene_column import InSceneColumnProvider
from ayon_core.tools.browser.sitesync_columns import (
    SiteSyncBrowserColumnProvider,
)
from ayon_core.tools.browser.view_defaults import BROWSER_VIEW_DEFAULTS
from ayon_core.tools.browser.ui.browser_group_by import (
    ATTRIBUTE_GROUP_PREFIXES,
    BUILTIN_GROUPS,
    GROUP_BY_NONE_KEY,
    GROUP_BY_PRODUCT_KEY,
    GROUP_BY_PRODUCT_TYPE_KEY,
    GROUP_BY_STATUS_KEY,
    GROUP_BY_TAGS_KEY,
    GROUP_BY_TASK_TYPE_KEY,
    GroupByOption,
    GroupBySource,
    build_attribute_groups,
    parse_attribute_group_key,
)
from ayon_core.tools.browser.server_capabilities import (
    server_supports_contains_operator,
    server_supports_folder_filter,
    server_supports_latest_per_folder,
    server_supports_representation_filter,
    server_supports_version_statistics,
)
from ayon_core.tools.browser.ui.browser_queries import (
    EMPTY_ROW,
    get_product_sort_by,
    get_products_query,
    get_sort_by,
    get_version_group_counts_query,
    get_version_ids_query,
    get_versions_query,
)
from ayon_core.tools.browser.ui.browser_types import (
    ENTITY_LIST_CATEGORIES,
    BrowserSlicerCategory,
)

log = Logger.get_logger(__name__)

# Maximum number of pages to fetch when building product group headers.
# Each page contains up to 1 000 products, so this caps the total at
# 50 000 products before a warning is logged.
_MAX_GROUP_PAGES: int = 50

# Page size of the ids-only query collecting the versions of a group.
_VERSION_IDS_PAGE_SIZE: int = 1000

# Columns queried for the grid, whose cards show the thumbnail, status and
# product type (along with names that are always queried). The product
# type's icon and color resolve through its base type.
_GRID_COLUMN_KEYS: frozenset[str] = frozenset({
    "thumb",
    "status",
    "productType",
    "productBaseType",
})

# Columns queried whatever the table shows, for the inspector.
_INSPECTOR_COLUMN_KEYS: frozenset[str] = frozenset({
    "thumb",
    "status",
    "author",
    "createdAt",
    "tags",
})

# Operator of a condition matching text typed into a filter, holding the
# typed parts as its value. Internal only: each part is turned into a
# 'contains' or 'like' condition before the filter is sent to the server.
_TEXT_MATCH_OPERATOR = "textMatch"


def _text_match_parts(values: list[str]) -> list[str]:
    """Return the parts of typed text values, any of which may match.

    Args:
        values: Typed text values, see :func:`split_filter_text`.

    Returns:
        The parts of all values.
    """
    return [part for value in values for part in split_filter_text(value)]


# Server filter operators and their negation, used to exclude values.
# 'like', 'contains' and 're' have no negated counterpart on the server.
_NEGATED_OPERATORS: dict[str, str] = {
    "eq": "ne",
    "ne": "eq",
    "lt": "gte",
    "gte": "lt",
    "gt": "lte",
    "lte": "gt",
    "isnull": "notnull",
    "notnull": "isnull",
    "in": "notin",
    "notin": "in",
    "includes": "excludes",
    "excludes": "includes",
    "includesany": "excludesany",
    "excludesany": "includesany",
    "includesall": "excludesall",
    "excludesall": "includesall",
}
# Operators that never match a null value in SQL, so their negation must
# explicitly accept nulls as well.
_NULL_UNAWARE_OPERATORS = {"eq", "ne", "lt", "gte", "gt", "lte", "in", "notin"}
_QUERY_CONDITION_KEYS = (
    "version_conditions",
    "product_conditions",
    "task_conditions",
    "folder_conditions",
    "representation_conditions",
)


#: Icon of an entity list by the entity type it holds, matching the
#: AYON frontend.
_ENTITY_LIST_TYPE_ICONS = {
    "folder": "folder",
    "task": "check_circle",
    "product": "inventory_2",
    "version": "layers",
    "representation": "view_in_ar",
    "workfile": "home_repair_service",
}
_REVIEW_SESSION_ICON = "subscriptions"
_ENTITY_LIST_FALLBACK_ICON = "list_alt"
_ENTITY_LIST_FOLDER_ICON = "snippet_folder"
_ENTITY_LIST_FOLDER_ID_PREFIX = "folder-"


@dataclass
class _ListEntityIds:
    """Entities of the entity lists selected in the slicer.

    Lists of different entity types narrow the versions together, each
    by its own entity type.
    """

    folder_ids: list[str] = field(default_factory=list)
    task_ids: list[str] = field(default_factory=list)
    product_ids: list[str] = field(default_factory=list)
    version_ids: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(
            self.folder_ids
            or self.task_ids
            or self.product_ids
            or self.version_ids
        )


@dataclass
class _GroupCounts:
    """Filter-aware version counts of a group-by axis.

    Attributes:
        counts: Number of versions per group value.
        total: Number of versions matching the filters, including those
            without a group value, or ``None`` when unknown.
        ungrouped: Number of versions matching the filters without a
            group value, or ``None`` when unknown.
    """

    counts: dict[str, int]
    total: int | None = None
    ungrouped: int | None = None


@dataclass
class _GroupVersionsFilter:
    """Query arguments narrowing the versions to one group header.

    Attributes:
        version_filter: Version filter merged into the active one.
        product_filter: Product filter merged into the active one.
        product_ids: Limit the versions to these products.
    """

    version_filter: str = ""
    product_filter: str = ""
    product_ids: list[str] | None = None


def _collect_product_base_types(
    definitions: list[dict[str, Any]],
    product_types: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Return every product base type the project can show, by name.

    A project's anatomy only defines the base types it customises, so
    that list alone leaves the Base Type filter with nothing to offer on
    a project that never touched them. The web UI resolves this the same
    way: it derives the base types from the product types in use, taking
    each one's appearance from the first product type that declares it.

    Args:
        definitions: ``productBaseTypes.definitions`` from the anatomy.
        product_types: The project's ``productTypes`` entries.

    Returns:
        Mapping of base type name to its definition. Anatomy definitions
        win over the derived ones.
    """
    output: dict[str, dict[str, Any]] = {}
    for product_type in product_types:
        base_name = product_type.get("baseType")
        if not base_name or base_name in output:
            continue
        output[base_name] = {
            "name": base_name,
            "icon": product_type.get("icon"),
            "color": product_type.get("color"),
        }
    for definition in definitions:
        name = definition.get("name")
        if name:
            output[name] = definition
    return output


def _folder_sort_key(folder: dict[str, Any]) -> str:
    """Return the case-insensitive label used to order sibling folders.

    ``ayon_api.get_folders`` returns folders in server order, which is not
    alphabetical. Sorting on the displayed label keeps the Browser
    hierarchy consistent with the Launcher, whose folder proxy model sorts
    case-insensitively on the same label.
    """
    return (folder.get("label") or folder.get("name") or "").lower()


def _normalize_entity_id(value: Any) -> str:
    """Return UUID-like entity IDs in AYON's compact hexadecimal form."""
    text = str(value)
    try:
        return uuid.UUID(text).hex
    except (ValueError, AttributeError):
        return text


def _parse_number(value: Any) -> int | float | None:
    """Parse a filter or group value of a numeric attribute.

    Values reach the controller as text, while the server stores numeric
    attributes as JSON numbers. Integral values are returned as ``int``,
    so ``"1920"`` and ``"1920.0"`` both become ``1920``.

    Args:
        value: Value to parse.

    Returns:
        The parsed number, or ``None`` when *value* is not a number.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if number.is_integer():
        return int(number)
    return number


def _timestamp_to_date(timestamp: str) -> str:
    """Convert a server timestamp to a human-readable local date.

    Server timestamps arrive in assorted ISO 8601 flavours (``Z`` suffix,
    numeric offsets, fractional seconds). ``arrow`` parses all of them and
    converts to the local timezone, matching how the legacy Loader tool
    presents publish times.

    Args:
        timestamp: ISO 8601 timestamp string or POSIX timestamp.

    Returns:
        Formatted local date string as DD-MM-YYYY HH:MM:SS, or ``""``
        when the value is empty or cannot be parsed.
    """
    if not timestamp:
        return ""
    try:
        local = arrow.get(timestamp).to("local")
    except Exception:  # noqa: BLE001 - server may send anything
        log.warning("Could not parse timestamp %r", timestamp)
        return str(timestamp)
    return local.strftime("%d-%m-%Y %H:%M:%S")


class BrowserWidgetController(QtCore.QObject):
    """Controller for the Browser widget.

    Centralises all business logic and data fetching for the Browser
    UI. Emits signals when state changes so that widgets can react.
    """

    project_changed = QtCore.Signal(str)  # type: ignore
    project_info_changed = QtCore.Signal()  # type: ignore
    category_changed = QtCore.Signal(str)  # type: ignore
    selection_changed = QtCore.Signal(list)  # type: ignore
    group_by_options_changed = QtCore.Signal(dict)  # type: ignore
    my_tasks_filter_changed = QtCore.Signal(bool)  # type: ignore
    products_group_changed = QtCore.Signal()  # type: ignore

    def __init__(
        self,
        loader_controller: BrowserController,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._loader_controller = loader_controller
        self._current_project: str = ""
        self._current_category: str = (
            BrowserSlicerCategory.HIERARCHY.value
        )
        self._project_info: dict[str, Any] = {}
        self._appearance_defaults: dict[str, dict[str, Any]] = {}
        self._boolean_attr_defaults: dict[str, dict[str, bool]] = {}
        self._user_full_names: dict[str, str] = {}
        self._entity_lists_cache: list[dict[str, Any]] = []
        self._entity_list_folders_cache: list[dict[str, Any]] = []
        self._entity_lists_loaded: bool = False
        # Cursor of every page that can be fetched next, keyed by
        # ``_page_key()`` + page number.
        self._page_cursors: dict[tuple[Any, ...], str] = {}
        # Filter-aware group counts, keyed by pagination generation and
        # group-by key. Sorting does not change them, anything that does
        # (filters, selection, refresh) starts a new generation.
        self._group_counts_cache: dict[tuple[int, str], _GroupCounts] = {}
        # Product ids of each Product group header, keyed by the product
        # name the header is grouped by. Filled with the headers.
        self._product_ids_by_group_name: dict[str, list[str]] = {}
        self._pagination_generation: int = 0
        self._tree_mode = (
            BROWSER_VIEW_DEFAULTS.group_by_key != GROUP_BY_NONE_KEY
        )
        self._selected_folder_ids: list[str] = []
        self._selected_task_ids: list[str] = []
        self._list_entity_ids = _ListEntityIds()
        self._version_attributes: dict[str, Any] = {}
        self._attributes_by_scope: dict[
            str, dict[str, dict[str, Any]]
        ] = {}
        self._group_by_options: dict[str, GroupByOption] = {
            option.key: option for option in BUILTIN_GROUPS
        }
        self._group_by_key = BROWSER_VIEW_DEFAULTS.group_by_key
        self._hide_empty_groups = (
            not BROWSER_VIEW_DEFAULTS.show_empty_groups
        )
        self._include_folder_children = (
            BROWSER_VIEW_DEFAULTS.include_children
        )
        self._featured_version_order: list[str] = [
            *BROWSER_VIEW_DEFAULTS.featured_version_order,
        ]
        self._latest_per_folder = BROWSER_VIEW_DEFAULTS.latest_per_folder
        self._my_tasks_filter_enabled: bool = False
        self._folder_id_scope: set[str] | None = None
        self._task_id_scope: set[str] | None = None
        self._query_filter_criteria: list[
            tuple[str, list[str], bool, bool]
        ] = []
        self._display_type: str = BROWSER_VIEW_DEFAULTS.display_type
        # Columns visible in the table, queried while it is displayed.
        self._table_column_keys: set[str] = set()
        self._ungroup_empty_values: bool = (
            BROWSER_VIEW_DEFAULTS.ungroup_empty_values
        )
        self._loaders_grouping: LoadersGrouping = (
            BROWSER_VIEW_DEFAULTS.loaders_grouping
        )
        self._requested_column_keys: set[str] | None = None
        # Project info by project name, '(fetch time, data)'
        self._project_info_cache: dict[str, tuple[float, dict]] = {}
        self._project_info_requests: set[str] = set()
        # Increased on reset, results of fetches started before are ignored
        self._project_info_generation = 0
        loader_controller.register_event_callback(
            "controller.reset.finished",
            self._on_loader_controller_reset,
        )
        loader_controller.register_event_callback(
            "products.group.changed",
            self._on_products_group_changed,
        )
        column_services = BrowserColumnServices(loader_controller)
        self._column_manager = BrowserColumnManager(
            providers=[
                SiteSyncBrowserColumnProvider(column_services),
                InSceneColumnProvider(loader_controller=loader_controller),
            ],
        )
        self.log = Logger.get_logger(self.__class__.__name__)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def current_project(self) -> str:
        """Return the currently active project name."""
        return self._current_project

    @property
    def include_folder_children(self) -> bool:
        """Return whether hierarchy queries include descendant folders."""
        return self._include_folder_children

    def set_include_folder_children(self, enabled: bool) -> None:
        """Set descendant-folder querying for the selected folders.

        Applies to the folders of the Hierarchy slicer and to those of
        the folder lists of the Lists slicer.
        """
        enabled = bool(enabled)
        if self._include_folder_children == enabled:
            return
        self._include_folder_children = enabled
        self._reset_pagination()

    def set_requested_columns(self, column_keys: set[str]) -> bool:
        """Set visible table columns and return whether the query changed.

        The columns are queried only while the table is displayed, the
        grid queries just what its cards show.
        """
        self._table_column_keys = set(column_keys)
        return self._update_requested_columns()

    @property
    def display_type(self) -> str:
        """Return the displayed view, ``"table"`` or ``"grid"``."""
        return self._display_type

    def set_display_type(self, display_type: str) -> bool:
        """Set the displayed view.

        Args:
            display_type: ``"table"`` or ``"grid"``.

        Returns:
            Whether the loaded rows are outdated and must be fetched
            again, because the queried fields or the grouping changed.
        """
        if display_type == self._display_type:
            return False
        ungrouped = self.ungroups_empty_values
        self._display_type = display_type
        columns_changed = self._update_requested_columns()
        if self.ungroups_empty_values == ungrouped:
            return columns_changed
        self._reset_pagination()
        return True

    def _update_requested_columns(self) -> bool:
        """Update the query columns for the displayed view.

        Returns:
            Whether the query columns changed.
        """
        if self._display_type == "grid":
            column_keys = set(_GRID_COLUMN_KEYS)
        else:
            column_keys = set(self._table_column_keys)
        if self._requested_column_keys == column_keys:
            return False
        self._requested_column_keys = column_keys
        self._reset_pagination()
        return True

    @property
    def ungroup_empty_values(self) -> bool:
        """Return whether versions without a group value stay ungrouped.

        This is the user setting, see :attr:`ungroups_empty_values` for
        whether it currently applies.
        """
        return self._ungroup_empty_values

    @property
    def ungroups_empty_values(self) -> bool:
        """Return whether versions without a group value are ungrouped.

        They are only ungrouped in the table, the grid shows every row at
        the root as a group, so there they get a group of their own.
        """
        return self._ungroup_empty_values and self._display_type == "table"

    def set_ungroup_empty_values(self, enabled: bool) -> bool:
        """Set whether versions without a group value stay ungrouped.

        Args:
            enabled: List them below the groups instead of in a group of
                their own.

        Returns:
            Whether the loaded rows are outdated and must be fetched
            again.
        """
        enabled = bool(enabled)
        if enabled == self._ungroup_empty_values:
            return False
        ungrouped = self.ungroups_empty_values
        self._ungroup_empty_values = enabled
        if self.ungroups_empty_values == ungrouped:
            return False
        self._reset_pagination()
        return True

    @property
    def loaders_grouping(self) -> LoadersGrouping:
        """Return how the actions menu groups loaders in submenus.

        A grouped loader that loads per representation gets a single
        submenu listing the representations, instead of an entry for each
        of them.
        """
        return self._loaders_grouping

    def set_loaders_grouping(self, grouping: LoadersGrouping) -> None:
        """Set how the actions menu groups loaders in submenus."""
        self._loaders_grouping = grouping

    def get_extension_columns(self) -> list[TableColumn]:
        """Return columns contributed by enabled addons."""
        return self._column_manager.get_columns(self._get_column_context())

    def get_extension_filters(self) -> list[FilterEntry]:
        """Return filters contributed by enabled addons."""
        return self._column_manager.get_filters(self._get_column_context())

    def get_extension_filter_keys(self) -> set[str]:
        """Return filter keys handled locally after row enrichment."""
        return self._column_manager.get_filter_keys(
            self._get_column_context()
        )

    def prepare_column_providers(self) -> None:
        """Let column providers read host data before rows are fetched.

        Must be called on the main thread, page fetches enrich the rows
        on worker threads.
        """
        self._column_manager.prepare(self._get_column_context())

    def enrich_loaded_rows(self, rows: list[dict[str, Any]]) -> None:
        """Re-run column-provider enrichment on already-loaded rows.

        Mutates *rows* in place. A provider that owns no currently
        visible column and no active filter is skipped for free by
        `BrowserColumnManager.enrich_rows`, so calling this when nothing
        is listening is inexpensive.
        """
        context = self._get_column_context()
        self._column_manager.prepare(context)
        self._column_manager.enrich_rows(context, rows)

    @property
    def current_category(self) -> str:
        """Return the currently active slicer category."""
        return self._current_category

    @property
    def project_info(self) -> dict[str, Any]:
        """Return project metadata dict."""
        return self._project_info

    @property
    def version_attributes(self) -> dict[str, Any]:
        """Return version attributes dict."""
        return self._version_attributes

    @property
    def attributes_by_scope(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Return custom attribute definitions grouped by entity scope."""
        return self._attributes_by_scope

    def _server_supports(
        self, capability: Callable[[], bool], label: str
    ) -> bool:
        """Return a server capability, ``False`` when it can't be checked.

        Args:
            capability: Capability check of
                :mod:`ayon_core.tools.browser.server_capabilities`.
            label: What the capability is, for the log.
        """
        try:
            return capability()
        except Exception:
            # Not cached, so a temporary connection problem is retried
            # the next time this is asked.
            self.log.debug(
                "Failed to check for %s support", label, exc_info=True
            )
            return False

    # TODO: Backwards compatibility for AYON server < 1.16.7.
    #   Remove this once 1.16.7 is the minimum supported server.
    @property
    def supports_representation_filter(self) -> bool:
        """Whether the server can filter versions by representations.

        Servers up to 1.16.6 have no ``representationFilter`` argument
        on the versions resolver.
        """
        return self._server_supports(
            server_supports_representation_filter, "representation filter"
        )

    # TODO: Backwards compatibility for AYON server < 1.16.1.
    #   Remove this once 1.16.1 is the minimum supported server.
    @property
    def supports_folder_filter(self) -> bool:
        """Whether the server can filter versions by their folders.

        Servers up to 1.16.0 have no ``folderFilter`` argument on the
        versions and products resolvers.
        """
        return self._server_supports(
            server_supports_folder_filter, "folder filter"
        )

    # TODO: Backwards compatibility for AYON server < 1.16.1.
    #   Remove this once 1.16.1 is the minimum supported server.
    @property
    def supports_latest_per_folder(self) -> bool:
        """Whether the server can list the latest version per folder.

        Servers up to 1.16.0 have no ``latestPerFolder`` argument on the
        versions resolver.
        """
        return self._server_supports(
            server_supports_latest_per_folder, "latest per folder"
        )

    # TODO: Backwards compatibility for AYON server < 1.17.5.
    #   Remove this once 1.17.5 is the minimum supported server.
    @property
    def supports_contains_operator(self) -> bool:
        """Whether the server's filters take the 'contains' operator.

        Servers up to 1.17.4 match typed text with an escaped 'like'
        pattern instead.
        """
        return self._server_supports(
            server_supports_contains_operator, "contains operator"
        )

    @property
    def has_selection(self) -> bool:
        """Return whether the slicer has at least one selected entity."""
        return bool(self._selected_folder_ids)

    @property
    def tree_mode(self) -> bool:
        """Return whether tree mode is currently active."""
        return self._tree_mode

    @property
    def selected_folder_id(self) -> str:
        """Return the first selected folder ID, or empty string."""
        if self._selected_folder_ids:
            return self._selected_folder_ids[0]
        return ""

    @property
    def group_by(self) -> GroupByOption:
        """Return the current group-by option."""
        return self._group_by_options.get(
            self._group_by_key, self._group_by_options[GROUP_BY_NONE_KEY]
        )

    @property
    def group_by_key(self) -> str:
        """Return key of the current group-by option."""
        return self._group_by_key

    def get_group_by_options(self) -> list[GroupByOption]:
        """Return available group-by options, including custom attrs."""
        return list(self._group_by_options.values())

    def get_folder_id_path(self, folder_id: str) -> list[str]:
        """Return folder IDs from the project root to the target folder.

        Returns an empty path when no project is active: querying the
        hierarchy without one asks the server for ``/projects//hierarchy``,
        which 404s.
        """
        if not self._current_project or not folder_id:
            return []
        folder_items = self._loader_controller.get_folder_items(
            self._current_project
        )
        path = []
        item = folder_items.get(folder_id)
        while item is not None:
            path.append(item.entity_id)
            item = folder_items.get(item.parent_id)
        path.reverse()
        return path

    @property
    def hide_empty_groups(self) -> bool:
        """Return whether empty group headers should be hidden."""
        return self._hide_empty_groups

    @property
    def featured_version_order(self) -> list[str]:
        """Return the current featured-version priority order.

        Returns:
            A copy of the ordered list of GraphQL featured-version type
            keys (e.g. ``["latestDone", "latest", "hero"]``).
        """
        return list(self._featured_version_order)

    @property
    def latest_per_folder(self) -> bool:
        """Return whether only the latest version per folder is shown."""
        return self._latest_per_folder

    def set_latest_per_folder(self, enabled: bool) -> None:
        """Set whether the query returns one latest version per folder."""
        enabled = bool(enabled)
        if self._latest_per_folder == enabled:
            return
        self._latest_per_folder = enabled
        self._reset_pagination()

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def set_project(self, project_name: str) -> None:
        """Set the active project and refresh data.

        Args:
            project_name: AYON project name to activate.
        """
        if self._current_project == project_name:
            return
        self._current_project = project_name
        self._entity_lists_cache = []
        self._entity_list_folders_cache = []
        self._entity_lists_loaded = False
        self._reset_pagination()
        self._selected_folder_ids = []
        self._selected_task_ids = []
        self._list_entity_ids = _ListEntityIds()
        # Keep the "My Tasks" filter sticky across a project switch,
        # just re-resolved against the new project.
        self._recompute_my_tasks_scope()
        # Project info needs several server requests, when not cached it
        #   is fetched in the task queue so the switch does not block the
        #   UI. 'project_info_changed' is emitted once it is applied.
        project_info_data = self._get_cached_project_info(project_name)
        if project_info_data is None:
            self._request_project_info(project_name)
        else:
            self._apply_project_info(project_info_data)
        # Only the Reviews and Lists categories read the lists, so a
        # project switch while Hierarchy is showing leaves it for later.
        if self._is_entity_list_category():
            self._ensure_entity_lists()
        self.project_changed.emit(project_name)
        if project_info_data is not None:
            self.project_info_changed.emit()

    def set_category(self, category: str) -> None:
        """Set the active slicer category.

        Resets per-category state so switching back and forth between
        ``Hierarchy`` and ``Reviews`` or ``Lists`` never leaves stale
        group-by or tree-mode flags behind.  Reviews and Lists are always
        a flat version list, while Hierarchy restores the group-by /
        tree-mode combination derived from the current ``group_by_key``.

        Args:
            category: Category name, e.g. ``"Hierarchy"``, ``"Reviews"``
                or ``"Lists"``.
        """
        if self._current_category == category:
            return
        self._current_category = category
        self._selected_folder_ids = []
        self._selected_task_ids = []
        self._list_entity_ids = _ListEntityIds()

        if self._is_entity_list_category():
            # Entering Reviews or Lists is the first point the entity
            # lists are actually needed, and this runs on the main
            # thread - which :meth:`_ensure_entity_lists` requires.
            self._ensure_entity_lists()
            # Reviews and Lists are always flat — drop any grouping/tree
            # state that was active in the Hierarchy view so the table
            # fetch path takes the plain flat-version branch.
            self._group_by_key = GROUP_BY_NONE_KEY
            self._tree_mode = False
        else:
            # Restore tree-mode consistent with the active group-by.
            self._tree_mode = self._group_by_key != GROUP_BY_NONE_KEY
        self._reset_pagination()
        self.category_changed.emit(category)

    def set_my_tasks_filter(self, enabled: bool) -> None:
        """Toggle the "My Tasks" slicer filter.

        Unlike the table's :meth:`set_filter_criteria`, this scopes
        which folders the Hierarchy tree fetches at all, so toggling
        it resets and re-fetches the tree.

        Args:
            enabled: Whether the filter should be active.
        """
        enabled = bool(enabled)
        if enabled == self._my_tasks_filter_enabled:
            return
        self._my_tasks_filter_enabled = enabled
        self._recompute_my_tasks_scope()
        self._reset_pagination()
        self.my_tasks_filter_changed.emit(enabled)

    @property
    def my_tasks_filter_enabled(self) -> bool:
        """Return whether the "My Tasks" slicer filter is active.

        Used by ``BrowserTable`` to capture the filter into a saved
        View (see ``_capture_view_extras``).
        """
        return self._my_tasks_filter_enabled

    def _recompute_my_tasks_scope(self) -> None:
        """Recompute id scopes for the "My Tasks" filter.

        Resolves to the folders that directly own a task assigned to
        the current user, widened to include every ancestor folder so
        the tree can still be navigated down to them, plus the
        matching task ids themselves (consumed by
        ``BrowserTasksWidget`` to narrow the task list under a
        selected folder).
        """
        if not self._my_tasks_filter_enabled or not self._current_project:
            self._folder_id_scope = None
            self._task_id_scope = None
            return

        entity_ids = self._loader_controller.get_my_tasks_entity_ids(
            self._current_project
        )
        self._folder_id_scope = set(entity_ids.get("folder_ids") or [])
        self._task_id_scope = set(entity_ids.get("task_ids") or [])

    def get_folder_id_scope(self) -> set[str] | None:
        """Return folder ids implied by the active "My Tasks" filter.

        Returns:
            The set of folder ids to restrict the folder list to, or
            ``None`` when no id-scoping filter is active.
        """
        return self._folder_id_scope

    def get_task_id_scope(self) -> set[str] | None:
        """Return task ids implied by the active "My Tasks" filter.

        Returns:
            The set of task ids to restrict the task list to, or
            ``None`` when no id-scoping filter is active.
        """
        return self._task_id_scope

    def on_tree_selection_changed(
        self, ids: list[str]
    ) -> None:
        """Handle a selection change in the tree view.

        Args:
            ids: IDs of the selected entities, or empty list when
                the selection is cleared.
        """
        previous_folder_ids = self._selected_folder_ids
        previous_list_entity_ids = self._list_entity_ids
        self._selected_folder_ids = list(ids)
        self._list_entity_ids = _ListEntityIds()  # always clear first

        if self._is_entity_list_category() and ids:
            self._list_entity_ids = self._get_entity_list_entity_ids(ids)

        if (
            self._selected_folder_ids == previous_folder_ids
            and self._list_entity_ids == previous_list_entity_ids
        ):
            return

        self._reset_pagination()
        self.selection_changed.emit(ids)

    def set_selected_task_ids(self, task_ids: list[str]) -> None:
        self._selected_task_ids = task_ids

    def set_tree_mode(self, enabled: bool) -> None:
        """Enable or disable tree mode for the version table.

        Args:
            enabled: When ``True``, the table shows root folders as
                expandable nodes instead of a flat version list.
        """
        self._tree_mode = enabled
        self._reset_pagination()

    def set_group_by(self, group_by: GroupByOption | str) -> None:
        """Set the group-by mode for the version table.

        Args:
            group_by: Dynamic option key or :class:`GroupByOption`.
        """
        key = self._normalize_group_by_key(group_by)
        self._group_by_key = key
        self._reset_pagination()

    def set_hide_empty_groups(self, hide_empty: bool) -> None:
        """Set whether group headers with no rows should be hidden.

        Args:
            hide_empty: When ``True``, only groups with matching rows are
                shown. When ``False``, all configured groups are shown.
        """
        self._hide_empty_groups = hide_empty
        self._reset_pagination()

    def set_featured_version_order(self, order: list[str]) -> None:
        """Set the priority order used to pick the featured version.

        Args:
            order: Ordered list of GraphQL featured-version type keys
                (e.g. ``["latestDone", "latest", "hero"]``).  When
                group-by is set to ``"product"`` the pagination state is
                reset so the next page fetch will use the new order.
        """
        self._featured_version_order = list(order)
        if self._group_by_key == GROUP_BY_PRODUCT_KEY:
            self._reset_pagination()

    def set_filter_criteria(self, criteria: list[Any]) -> None:
        """Set filters that are sent to the versions GraphQL query."""
        key_aliases = {
            "product_name": "productName",
        }
        self._query_filter_criteria = [
            (
                key_aliases.get(str(item.key), str(item.key)),
                [str(value) for value in item.values],
                bool(item.use_substring),
                bool(getattr(item, "exclude", False)),
            )
            for item in criteria
            if item.values
        ]
        self._reset_pagination()

    def _get_query_filters(self) -> dict[str, Any]:
        included = [
            criterion
            for criterion in self._query_filter_criteria
            if not criterion[3]
        ]
        parts = self._build_query_filter_parts(included)
        for criterion in self._query_filter_criteria:
            if criterion[3]:
                self._add_excluded_query_filter_parts(parts, criterion)

        def encode(conditions: list[dict[str, Any]]) -> str:
            if not conditions:
                return ""
            return json.dumps({"conditions": conditions})

        return {
            "version_filter": encode(parts["version_conditions"]),
            "product_filter": encode(parts["product_conditions"]),
            "task_filter": encode(parts["task_conditions"]),
            "folder_filter": encode(parts["folder_conditions"]),
            "representation_filter": encode(
                parts["representation_conditions"]
            ),
            "featured_only": parts["featured_only"] or None,
            "featured_types": parts["featured_types"] or None,
            "search": parts["search"],
            "version_ids": parts["version_ids"],
            "has_reviewables": parts["has_reviewables"],
        }

    def _add_excluded_query_filter_parts(
        self,
        parts: dict[str, Any],
        criterion: tuple[str, list[str], bool, bool],
    ) -> None:
        """Add the server-side negation of an excluding criterion.

        The criterion is built like an including one and then negated.
        What cannot be negated on the server - a 'like' text match, a
        featured version or the product/version search - is left out of
        the query, so the rows come back unfiltered by it and the table's
        own filter excludes them locally instead.
        """
        excluded = self._build_query_filter_parts([criterion])
        if excluded["has_reviewables"] is not None:
            parts["has_reviewables"] = not excluded["has_reviewables"]

        condition_keys = [
            key for key in _QUERY_CONDITION_KEYS if excluded[key]
        ]
        # Conditions on different entities can't be negated as a whole.
        if len(condition_keys) != 1:
            return
        key = condition_keys[0]
        negated = self._negate_condition(
            {"operator": "and", "conditions": excluded[key]}
        )
        if negated is not None:
            parts[key].append(negated)

    @classmethod
    def _negate_condition(
        cls,
        condition: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Return a server filter condition matching the inverse.

        The server has no 'not' operator, so groups are negated using
        De Morgan's laws and each condition by its opposite operator.

        Args:
            condition: A condition or a group of conditions.

        Returns:
            The negated condition, or ``None`` when it contains an
            operator without an opposite, e.g. 'like'.
        """
        operator = condition.get("operator", "and")
        if "conditions" in condition:
            negated_conditions = []
            for child in condition["conditions"]:
                negated_child = cls._negate_condition(child)
                if negated_child is None:
                    return None
                negated_conditions.append(negated_child)
            if len(negated_conditions) == 1:
                return negated_conditions[0]
            return {
                "operator": "or" if operator == "and" else "and",
                "conditions": negated_conditions,
            }

        negated_operator = _NEGATED_OPERATORS.get(operator)
        if negated_operator is None:
            return None
        negated = {**condition, "operator": negated_operator}
        key = condition["key"]
        if (
            key.startswith("attrib.")
            and operator in _NULL_UNAWARE_OPERATORS
        ):
            # An unset attribute is null, which the original condition
            # never matched - so the negation has to.
            return {
                "operator": "or",
                "conditions": [
                    negated, {"key": key, "operator": "isnull"}
                ],
            }
        return negated

    def _build_query_filter_parts(
        self,
        criteria: list[tuple[str, list[str], bool, bool]],
    ) -> dict[str, Any]:
        """Build server query conditions matching the criteria's values.

        The exclude flag of each criterion is ignored here.
        """
        version_conditions: list[dict[str, Any]] = []
        product_conditions: list[dict[str, Any]] = []
        task_conditions: list[dict[str, Any]] = []
        folder_conditions: list[dict[str, Any]] = []
        representation_conditions: list[dict[str, Any]] = []
        featured_only: list[str] = []
        featured_types: list[str] = []
        search: str | None = None
        version_ids: list[str] | None = None
        has_reviewables: bool | None = None

        extension_filter_keys = self._column_manager.get_filter_keys(
            self._get_column_context()
        )
        for key, values, use_substring, _exclude in criteria:
            if key in extension_filter_keys:
                continue
            # "No/Has value" may be picked next to regular values; the
            # criterion then matches either of them.
            empty_value = next(
                (value for value in values if value in EMPTY_VALUE_OPTIONS),
                None,
            )
            if empty_value is not None:
                values = [
                    value
                    for value in values
                    if value not in EMPTY_VALUE_OPTIONS
                ]
            if key.startswith("attr:"):
                _, scope, attribute_name = key.split(":", 2)
                attribute_type = str(
                    self._attributes_by_scope
                    .get(scope, {})
                    .get(attribute_name, {})
                    .get("type", "")
                )
                attribute_key = f"attrib.{attribute_name}"
                is_list_attribute = attribute_type.startswith("list_of_")
                condition = None
                if attribute_type == "boolean" and values:
                    condition = {
                        "key": attribute_key,
                        "value": values[0].lower() == "true",
                        "operator": "eq",
                    }
                elif is_list_attribute and values:
                    # "in" compares the whole list against each value and
                    # never matches; a list matches when it holds any of
                    # the picked values, as in the web frontend.
                    condition = {
                        "key": attribute_key,
                        "value": values,
                        "operator": "includesany",
                    }
                elif (
                    attribute_type in {"integer", "float"}
                    and values
                    and not use_substring
                ):
                    condition = self._numeric_values_condition(
                        attribute_key, values
                    )
                elif values:
                    condition = {
                        "key": attribute_key,
                        "value": (
                            _text_match_parts(values)
                            if use_substring
                            else values
                        ),
                        "operator": (
                            _TEXT_MATCH_OPERATOR if use_substring else "in"
                        ),
                    }
                condition = self._or_empty_value_condition(
                    condition,
                    empty_value,
                    attribute_key,
                    is_list_attribute,
                )
                if condition is None:
                    continue
                if scope == "version":
                    version_conditions.append(condition)
                elif scope == "product":
                    product_conditions.append(condition)
                elif scope == "task":
                    task_conditions.append(condition)
                elif scope == "folder":
                    folder_conditions.append(condition)
                elif scope == "representation":
                    representation_conditions.append(condition)
                continue
            if key in {"featuredVersionType", "version"}:
                mapping = {
                    "Latest": "latest",
                    "Latest Done": "latestDone",
                    "Hero": "hero",
                }
                version_values = []
                featured_values = []
                for value in values:
                    featured_value = mapping.get(value)
                    if featured_value is not None:
                        featured_values.append(featured_value)
                    elif key == "version":
                        version_values.append(value)
                # 'featuredOnly' resolves "hero" to the regular version the
                # hero version was made from. Hero versions themselves are
                # the ones with a negative version number, so filter by
                # that to list the actual hero version entities.
                # NOTE: Combined with other featured types the server picks
                #   one version per product by priority, which can only be
                #   expressed using 'featuredOnly'.
                # The product group headers show the featured version of
                # these types, like the frontend does, so the header
                # matches the versions listed below it.
                featured_types.extend(featured_values)
                hero_only = featured_values == ["hero"]
                if hero_only:
                    featured_values = []
                featured_only.extend(featured_values)
                conditions = []
                if hero_only:
                    conditions.append({
                        "key": "version",
                        "value": 0,
                        "operator": "lt",
                    })
                if version_values:
                    conditions.append({
                        "key": "version",
                        "value": (
                            version_values[0]
                            if use_substring
                            else version_values
                        ),
                        "operator": (
                            "like" if use_substring else "in"
                        ),
                    })
                if len(conditions) > 1:
                    version_conditions.append({
                        "operator": "or",
                        "conditions": conditions,
                    })
                else:
                    version_conditions.extend(conditions)
                continue
            if key == "hasReviewables":
                selected = {value.lower() for value in values}
                if selected in ({"yes"}, {"true"}):
                    has_reviewables = True
                elif selected in ({"no"}, {"false"}):
                    has_reviewables = False
                continue
            if key == "product/version":
                search = " ".join(values)
                continue
            if empty_value is not None and key in {
                "author", "tags", "taskTags"
            }:
                is_list = key != "author"
                server_key = "tags" if is_list else "author"
                condition = None
                if values and is_list:
                    condition = {
                        "key": server_key,
                        "value": values,
                        "operator": "includesany",
                    }
                elif values:
                    condition = {
                        "key": server_key,
                        "value": (
                            _text_match_parts(values)
                            if use_substring
                            else values
                        ),
                        "operator": (
                            _TEXT_MATCH_OPERATOR if use_substring else "in"
                        ),
                    }
                condition = self._or_empty_value_condition(
                    condition, empty_value, server_key, is_list
                )
                if key == "taskTags":
                    task_conditions.append(condition)
                else:
                    version_conditions.append(condition)
                continue

            operator = _TEXT_MATCH_OPERATOR if use_substring else "in"
            condition = {
                "key": key,
                "value": (
                    _text_match_parts(values) if use_substring else values
                ),
                "operator": operator,
            }
            if key in {
                "productBaseType",
                "productType",
                "productName",
            }:
                if key == "productName":
                    condition["key"] = "name"
                product_conditions.append(condition)
            elif key == "folderName":
                folder_conditions.append({
                    "key": "name",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "task":
                condition = {**condition, "key": "name"} if values else None
                if empty_value is not None:
                    # Can't use `_or_empty_value_condition` because "id" is a
                    # UUID field server-side, which rejects "" as an entity id.
                    empty_condition = {
                        "key": "id",
                        "operator": (
                            "notnull" if empty_value == HAS_VALUE
                            else "isnull"
                        ),
                    }
                    condition = (
                        empty_condition if condition is None
                        else {
                            "operator": "or",
                            "conditions": [empty_condition, condition],
                        }
                    )
                if condition is not None:
                    task_conditions.append(condition)
            elif key == "taskType":
                task_conditions.append({
                    "key": "taskType",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "taskStatus":
                task_conditions.append({
                    "key": "status",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "taskTags":
                task_conditions.append({
                    "key": "tags",
                    "value": values,
                    "operator": "includesany",
                })
            elif key == "tags":
                version_conditions.append({
                    "key": "tags",
                    "value": values,
                    "operator": "includesany",
                })
            elif key == "productStatus":
                product_conditions.append({
                    "key": "status",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "folderStatus":
                folder_conditions.append({
                    "key": "status",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "representationName":
                representation_conditions.append({
                    "key": "name",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "representationExtension":
                extension_condition = self._build_extension_condition(values)
                if extension_condition is not None:
                    representation_conditions.append(extension_condition)
            elif key == "representationStatus":
                representation_conditions.append({
                    "key": "status",
                    "value": condition["value"],
                    "operator": condition["operator"],
                })
            elif key == "representationTags":
                representation_conditions.append({
                    "key": "tags",
                    "value": values,
                    "operator": "includesany",
                })
            else:
                version_conditions.append(condition)

        use_contains = self.supports_contains_operator
        return {
            "version_conditions": self._expand_text_match_conditions(
                version_conditions, use_contains
            ),
            "product_conditions": self._expand_text_match_conditions(
                product_conditions, use_contains
            ),
            "task_conditions": self._expand_text_match_conditions(
                task_conditions, use_contains
            ),
            "folder_conditions": self._expand_text_match_conditions(
                folder_conditions, use_contains
            ),
            "representation_conditions": (
                self._expand_text_match_conditions(
                    representation_conditions, use_contains
                )
            ),
            "featured_only": featured_only,
            "featured_types": featured_types,
            "search": search,
            "version_ids": version_ids,
            "has_reviewables": has_reviewables,
        }

    @staticmethod
    def _like_pattern(text: str) -> str:
        """Return a 'like' pattern matching *text* anywhere in a value.

        The server runs 'like' as SQL ``ILIKE``, which compares the whole
        value, so the text is wrapped in ``%`` to match part of it, like
        the table's local filter does. ``%``, ``_`` and backslashes in the
        text are escaped so they match literally.

        Args:
            text: Text to match.

        Returns:
            Case-insensitive pattern for the 'like' operator.
        """
        escaped = re.sub(r"([\\%_])", r"\\\1", text)
        return f"%{escaped}%"

    @classmethod
    def _expand_text_match_conditions(
        cls,
        conditions: list[dict[str, Any]],
        use_contains: bool,
    ) -> list[dict[str, Any]]:
        """Turn text match conditions into conditions the server takes.

        A text match condition holds the parts of the typed text, see
        :func:`split_filter_text`. Each part becomes a condition matching
        it literally anywhere in the value, using 'contains' or, on older
        servers, an escaped 'like' pattern. Several parts are combined
        into an 'or' group. A condition without any part is dropped.

        Args:
            conditions: Conditions, possibly nested in groups.
            use_contains: Whether the server takes the 'contains'
                operator.

        Returns:
            Conditions the server accepts.
        """
        output = []
        for condition in conditions:
            if "conditions" in condition:
                children = cls._expand_text_match_conditions(
                    condition["conditions"], use_contains
                )
                if not children:
                    continue
                if len(children) == 1:
                    output.append(children[0])
                    continue
                condition = {**condition, "conditions": children}
            elif condition.get("operator") == _TEXT_MATCH_OPERATOR:
                expanded = [
                    {
                        **condition,
                        "value": (
                            part if use_contains else cls._like_pattern(part)
                        ),
                        "operator": "contains" if use_contains else "like",
                    }
                    for part in condition["value"]
                ]
                if not expanded:
                    continue
                if len(expanded) == 1:
                    condition = expanded[0]
                else:
                    condition = {"operator": "or", "conditions": expanded}
            output.append(condition)
        return output

    @staticmethod
    def _build_extension_condition(
        values: list[str],
    ) -> dict[str, Any] | None:
        """Build a representation condition matching path extensions.

        Each value may hold several extensions separated by commas or
        whitespace, with or without the leading dot. The pattern is
        anchored to the end of ``attrib.path`` so ``exr`` does not match
        ``render.exr.json``. ``like`` is case-insensitive on the server,
        so ``.EXR`` matches too.

        Args:
            values: Extensions as entered in the filter.

        Returns:
            A single condition, an ``or`` group for multiple
            extensions, or ``None`` when no extension was given.
        """
        extensions: list[str] = []
        for value in values:
            for part in re.split(r"[\s,]+", value):
                extension = part.strip().lstrip(".")
                if extension and extension not in extensions:
                    extensions.append(extension)
        conditions = []
        for extension in extensions:
            # Escape the LIKE wildcards so they match literally.
            escaped = re.sub(r"([\\%_])", r"\\\1", extension)
            conditions.append({
                "key": "attrib.path",
                "value": f"%.{escaped}",
                "operator": "like",
            })
        if not conditions:
            return None
        if len(conditions) == 1:
            return conditions[0]
        return {"operator": "or", "conditions": conditions}

    @staticmethod
    def _empty_value_condition(
        key: str,
        is_list: bool,
        has_value: bool,
    ) -> dict[str, Any]:
        """Return a condition matching whether a field is empty.

        Mirrors the web frontend: a list is empty when it equals ``[]``,
        while a cleared text field may be stored as either null or ``""``,
        so both states count as empty.

        Args:
            key: Server filter key, e.g. ``"attrib.comment"``.
            is_list: Whether the field holds a list.
            has_value: Match non-empty values instead of empty ones.

        Returns:
            A condition or nested condition group.
        """
        if is_list:
            return {
                "key": key,
                "value": [],
                "operator": "ne" if has_value else "eq",
            }
        if has_value:
            return {
                "operator": "and",
                "conditions": [
                    {"key": key, "operator": "notnull"},
                    {"key": key, "value": "", "operator": "ne"},
                ],
            }
        return {
            "operator": "or",
            "conditions": [
                {"key": key, "operator": "isnull"},
                {"key": key, "value": "", "operator": "eq"},
            ],
        }

    @staticmethod
    def _numeric_values_condition(
        key: str,
        values: list[str],
    ) -> dict[str, Any] | None:
        """Build a condition matching a numeric attribute to any value.

        The server compares ``in`` values of a JSON field as quoted text,
        so a number never matches, and its float list cast is invalid.
        JSON equality compares numbers by value, so each value gets its
        own ``eq`` condition, joined with OR.

        Args:
            key: Server filter key of the attribute.
            values: Picked values as text.

        Returns:
            The condition, or ``None`` when no value is a number.
        """
        conditions = [
            {"key": key, "value": number, "operator": "eq"}
            for number in (_parse_number(value) for value in values)
            if number is not None
        ]
        if not conditions:
            return None
        if len(conditions) == 1:
            return conditions[0]
        return {"operator": "or", "conditions": conditions}

    @classmethod
    def _or_empty_value_condition(
        cls,
        condition: dict[str, Any] | None,
        empty_value: str | None,
        key: str,
        is_list: bool,
    ) -> dict[str, Any] | None:
        """Combine a value condition with a "No/Has value" one using OR.

        Args:
            condition: Condition for the regular values, if any.
            empty_value: ``NO_VALUE``, ``HAS_VALUE`` or ``None``.
            key: Server filter key of the field.
            is_list: Whether the field holds a list.

        Returns:
            The combined condition, or ``None`` when there is neither.
        """
        if empty_value is None:
            return condition
        empty_condition = cls._empty_value_condition(
            key, is_list, empty_value == HAS_VALUE
        )
        if condition is None:
            return empty_condition
        return {
            "operator": "or",
            "conditions": [empty_condition, condition],
        }

    @staticmethod
    def _decode_attributes(value: Any) -> dict[str, Any]:
        """Decode an ``allAttrib`` GraphQL value defensively."""
        if isinstance(value, dict):
            return value
        if not value:
            return {}
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return decoded if isinstance(decoded, dict) else {}

    @staticmethod
    def _merge_query_filters(*filters: str) -> str:
        conditions: list[dict[str, Any]] = []
        for value in filters:
            if value:
                conditions.extend(json.loads(value).get("conditions", []))
        return json.dumps({"conditions": conditions}) if conditions else ""

    def _version_query_kwargs(
        self,
        query_filters: dict[str, Any],
        version_filter: str | None = None,
        product_filter: str | None = None,
    ) -> dict[str, Any]:
        """Return the filter arguments every version-page query shares.

        Args:
            query_filters: Result of :meth:`_get_query_filters`.
            version_filter: Overrides the version filter from
                *query_filters* - used when a group header narrows it.
            product_filter: Overrides the product filter the same way.

        Returns:
            Keyword arguments for :meth:`_get_versions_page`.
        """
        return {
            "version_filter": (
                query_filters["version_filter"]
                if version_filter is None
                else version_filter
            ),
            "product_filter": (
                query_filters["product_filter"]
                if product_filter is None
                else product_filter
            ),
            "task_filter": query_filters["task_filter"],
            "folder_filter": query_filters["folder_filter"],
            "representation_filter": query_filters["representation_filter"],
            "featured_only": query_filters["featured_only"],
            "latest_per_folder": (
                self._latest_per_folder
                and self._group_by_key != GROUP_BY_PRODUCT_KEY
            ),
            "search": query_filters["search"],
            "has_reviewables": query_filters["has_reviewables"],
        }

    @staticmethod
    def _page_cursor(
        page_info: dict[str, Any], descending: bool
    ) -> tuple[bool, str]:
        """Return the has-more flag and cursor for the traversal direction.

        Descending pages are requested with ``last``/``before``. The AYON
        server answers those with ``ORDER BY ... DESC`` and returns the
        edges in that (descending) order without reversing them, so the
        ``startCursor`` is the *highest* row of the page and the
        ``endCursor`` the *lowest* one. The next descending page is
        everything ``before`` the lowest row, i.e. ``endCursor`` - the
        same cursor the AYON frontend uses. Using ``startCursor`` would
        refetch the current page shifted by a single row.

        Args:
            page_info: ``pageInfo`` of the connection.
            descending: Whether the page was fetched descending.

        Returns:
            Tuple of (has more pages, cursor of the next page).
        """
        if descending:
            return page_info["hasPreviousPage"], page_info["endCursor"]
        return page_info["hasNextPage"], page_info["endCursor"]

    def _page_key(
        self,
        parent_id: str | None,
        sort_by: str | None,
        descending: bool,
    ) -> tuple[Any, ...]:
        """Return the key pagination state of one listing is stored under.

        The key holds everything that defines the order of the listing.
        A cursor encodes the values of the sort columns of the last row,
        so a cursor of one sort order must never be used with another.
        Fetches run in parallel worker threads, so a slow page of the
        previous sort (or selection) can finish after the new listing
        already started. With the sort and generation in the key, such a
        page stores its cursor where the new listing never looks.

        Args:
            parent_id: Parent row id, ``None`` for the root listing.
            sort_by: GraphQL ``sortBy`` value, or ``None``.
            descending: Whether the listing is descending.

        Returns:
            Hashable key, to be extended with the page number.
        """
        return (
            self._pagination_generation, parent_id, sort_by, descending
        )

    def _get_page_cursor(
        self, page_key: tuple[Any, ...], page_number: int
    ) -> str | None:
        """Return the cursor to fetch a page with.

        Args:
            page_key: Key from :meth:`_page_key`.
            page_number: Zero-based page index.

        Returns:
            Cursor of the page, an empty string for the first page, or
            ``None`` when there is no such page to fetch.
        """
        if page_number == 0:
            return ""
        return self._page_cursors.get((*page_key, page_number))

    def _store_next_page_cursor(
        self,
        page_key: tuple[Any, ...],
        page_number: int,
        cursor: str,
        page_info: dict[str, Any],
        descending: bool,
    ) -> None:
        """Remember the cursor of the page following a fetched page.

        Args:
            page_key: Key from :meth:`_page_key`.
            page_number: Zero-based index of the fetched page.
            cursor: Cursor the fetched page was requested with.
            page_info: ``pageInfo`` of the fetched page.
            descending: Whether the page was fetched descending.
        """
        has_more, next_cursor = self._page_cursor(page_info, descending)
        if not has_more:
            return
        if not next_cursor or next_cursor == cursor:
            self.log.warning(
                "Stopping version pagination because the cursor did not "
                "advance from %r.",
                cursor,
            )
            return
        self._page_cursors[(*page_key, page_number + 1)] = next_cursor

    def _fetch_filtered_versions_page(
        self,
        query_filters: dict[str, Any],
        page_key: tuple[Any, ...],
        page_number: int,
        page_size: int,
        cursor: str,
        sort_by: str | None,
        descending: bool,
        version_filter: str,
        product_filter: str,
        product_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch a page of version rows narrowed down by a group-by.

        Args:
            query_filters: Result of :meth:`_get_query_filters`.
            page_key: Key from :meth:`_page_key`.
            page_number: Zero-based page index.
            page_size: Number of rows per page.
            cursor: Cursor the page is requested with.
            sort_by: GraphQL ``sortBy`` value, or ``None``.
            descending: Whether to sort in descending order.
            version_filter: Version filter merged into the active one.
            product_filter: Product filter merged into the active one.
            product_ids: Limit the versions to these products.

        Returns:
            List of version row dicts.
        """
        edges, page_info = self._get_versions_page(
            self._current_project,
            None,
            page_size,
            cursor=cursor,
            sort_by=sort_by,
            descending=descending,
            version_ids=None,
            include_folder_children=self._include_folder_children,
            folder_ids=self._selected_folder_ids or None,
            product_ids=product_ids,
            **self._version_query_kwargs(
                query_filters,
                self._merge_query_filters(
                    query_filters["version_filter"], version_filter
                ),
                self._merge_query_filters(
                    query_filters["product_filter"], product_filter
                ),
            ),
        )
        rows = [self._transform_version_edge(e) for e in edges]
        self._store_next_page_cursor(
            page_key, page_number, cursor, page_info, descending
        )
        return rows

    def fetch_versions_page(
        self,
        page_number: int,
        page_size: int,
        sort_key: str | None = None,
        descending: bool = False,
        parent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch and enrich one Browser page."""
        rows = self._fetch_versions_page_base(
            page_number,
            page_size,
            sort_key,
            descending,
            parent_id,
        )
        return self._column_manager.enrich_rows(
            self._get_column_context(),
            rows,
        )

    def _fetch_versions_page_base(
        self,
        page_number: int,
        page_size: int,
        sort_key: str | None,
        descending: bool,
        parent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch a page of version rows for the table.

        Translates the UI ``sort_key`` column name to a valid GraphQL
        ``sortBy`` value using :func:`get_sort_by`.  Columns without
        a ``sortBy`` value are unsortable server-side; the call
        proceeds without a sort parameter so the server falls back to
        its default ordering (``creation_order``).

        In tree mode with ``parent_id=None``, returns root folder rows
        instead of version rows.  When ``parent_id`` is set, returns
        version rows for that folder using a per-folder pagination cursor.

        Args:
            page_number: Zero-based page index (used to look up the
                pagination cursor).
            page_size: Number of rows per page.
            sort_key: Column key to sort by, or ``None``.
            descending: Whether to sort in descending order.
            parent_id: Row ``id`` of the parent node when fetching
                child rows in tree mode, or ``None`` for root level.

        Returns:
            List of row dicts suitable for
            :class:`~ayon_ui_qt.components.table_model.PaginatedTableModel`.
        """
        if not self._current_project:
            self.log.debug(
                "fetch_versions_page called with no project set, "
                "returning empty page."
            )
            return []
        if not self._selected_folder_ids:
            self.log.debug(
                "fetch_versions_page called without a slicer selection, "
                "returning empty page."
            )
            return []

        sort_by = get_sort_by(sort_key)
        page_key = self._page_key(parent_id, sort_by, descending)
        cursor = self._get_page_cursor(page_key, page_number)
        query_filters = self._get_query_filters()
        self.log.debug(
            "fetch_versions_page: page=%d sort_key=%r sort_by=%r "
            "descending=%r cursor=%r parent_id=%r",
            page_number,
            sort_key,
            sort_by,
            descending,
            cursor,
            parent_id,
        )

        # -- Group-by mode -----------------------------------------------
        if (
            self._current_category == BrowserSlicerCategory.HIERARCHY.value
            and self.group_by_key != GROUP_BY_NONE_KEY
        ):
            # Root level: group header rows, followed by the versions that
            # have no value to be grouped by.
            if parent_id is None:
                # Group headers are computed in one shot on page 0, later
                # pages only continue the ungrouped versions.
                ungrouped_filters = (
                    self._build_ungrouped_filter(self.group_by)
                    if self.ungroups_empty_values
                    else None
                )
                cached_counts = self._group_counts_cache.get(
                    (self._pagination_generation, self.group_by_key)
                )
                if (
                    ungrouped_filters is None
                    or cursor is None
                    # Counts of the current filters are known already
                    # (e.g. on a re-sort) and nothing is ungrouped.
                    or (
                        cached_counts is not None
                        and cached_counts.ungrouped == 0
                    )
                ):
                    if page_number > 0:
                        return []
                    return self._fetch_group_headers(sort_by, descending)

                version_filter, product_filter = ungrouped_filters
                fetch_ungrouped = partial(
                    self._fetch_filtered_versions_page,
                    query_filters,
                    page_key,
                    page_number,
                    page_size,
                    cursor,
                    sort_by,
                    descending,
                    version_filter,
                    product_filter,
                )
                if page_number > 0:
                    return fetch_ungrouped()

                # Fetch the ungrouped versions while the group headers
                # are being built.
                with ThreadPoolExecutor(max_workers=1) as executor:
                    ungrouped_future = executor.submit(fetch_ungrouped)
                    rows = self._fetch_group_headers(sort_by, descending)
                    return rows + ungrouped_future.result()

            # Expanding a group header: fetch filtered versions.
            if parent_id.startswith("grp:"):
                group_filter = self._get_group_versions_filter(parent_id)
                if group_filter is None or cursor is None:
                    return []
                return self._fetch_filtered_versions_page(
                    query_filters,
                    page_key,
                    page_number,
                    page_size,
                    cursor,
                    sort_by,
                    descending,
                    group_filter.version_filter,
                    group_filter.product_filter,
                    product_ids=group_filter.product_ids,
                )

        # -- Default hierarchy / flat mode --------------------------------

        # Tree root: return folder rows so the model has expandable nodes.
        if (
            parent_id is None
            and self._tree_mode
            and self._current_category == BrowserSlicerCategory.HIERARCHY.value
        ):
            return self._fetch_root_folders(self._selected_folder_ids)

        # Child versions for a specific folder (tree-mode expand).
        if parent_id is not None:
            if cursor is None:
                return []
            # On the first page, prepend direct sub-folder rows so that
            # the tree can be navigated depth-first all the way down to
            # version leaves.
            folder_rows = (
                self._get_child_folder_rows(parent_id)
                if page_number == 0 and not self._include_folder_children
                else []
            )

            query_folder_ids = [parent_id]
            edges, page_info = self._get_versions_page(
                self._current_project,
                None,
                page_size,
                cursor=cursor,
                sort_by=sort_by,
                descending=descending,
                include_folder_children=self._include_folder_children,
                folder_ids=query_folder_ids,
                **self._version_query_kwargs(query_filters),
            )
            version_rows = [
                self._transform_version_edge(e)
                for e in edges
            ]
            self._store_next_page_cursor(
                page_key, page_number, cursor, page_info, descending
            )
            self.log.debug(
                "Received %d sub-folders and %d child version edges for "
                "folder %r, page info: %s",
                len(folder_rows),
                len(edges),
                parent_id,
                page_info,
            )
            return folder_rows + version_rows

        # Flat mode.
        folder_ids: list[str] | None = None
        product_ids: list[str] | None = None
        version_ids: list[str] | None = None
        query_kwargs = self._version_query_kwargs(query_filters)
        if self._is_entity_list_category():
            list_entity_ids = self._list_entity_ids
            if not list_entity_ids:
                # No list selected yet, or only empty ones — show nothing
                return []
            folder_ids = list_entity_ids.folder_ids or None
            product_ids = list_entity_ids.product_ids or None
            version_ids = list_entity_ids.version_ids or None
            query_kwargs["task_filter"] = self._merge_query_filters(
                query_kwargs["task_filter"],
                self._task_ids_filter(list_entity_ids.task_ids),
            )
        else:
            folder_ids = self._selected_folder_ids or None

        if cursor is None:
            return []

        edges, page_info = self._get_versions_page(
            self._current_project,
            None,
            page_size,
            cursor=cursor,
            sort_by=sort_by,
            descending=descending,
            version_ids=version_ids,
            folder_ids=folder_ids,
            product_ids=product_ids,
            include_folder_children=self._include_folder_children,
            **query_kwargs,
        )
        self.log.debug(
            "Received %d edges, page info: %s", len(edges), page_info
        )
        page = [
            self._transform_version_edge(e)
            for e in edges
        ]
        self._store_next_page_cursor(
            page_key, page_number, cursor, page_info, descending
        )
        return page

    def fetch_versions_page_batch(
        self,
        requests: list[BatchFetchRequest],
    ) -> dict[str | None, list[dict[str, Any]]]:
        """Fetch child pages for multiple parents in one batch callback.

        Group-by requests (``parent_id`` starts with ``"grp:"``) are
        delegated to :meth:`fetch_versions_page` individually because
        they carry heterogeneous filter parameters.

        Hierarchy requests are processed inside one worker-task callback,
        but each parent is fetched with its own cursor state to preserve
        correctness for cursor-based pagination.

        Args:
            requests: List of :class:`BatchFetchRequest` objects produced
                by :class:`PaginatedTableModel._dispatch_batch`.

        Returns:
            Dict mapping each ``parent_id`` to its list of row dicts,
            exactly as expected by
            :meth:`PaginatedTableModel._on_batch_ready`.
        """
        if not self._current_project:
            return {}
        if not self._selected_folder_ids:
            return {}

        result: dict[str | None, list[dict[str, Any]]] = {}
        query_filters = self._get_query_filters()

        # Separate group-by requests (must be fetched individually) from
        # plain hierarchy requests (can be batched).
        grp_requests: list[BatchFetchRequest] = []
        batch_requests: list[BatchFetchRequest] = []
        for req in requests:
            if req.parent_id and req.parent_id.startswith("grp:"):
                grp_requests.append(req)
            else:
                batch_requests.append(req)

        # -- Group-by fetches --------------------------------------------
        # Match the frontend's Promise.all behavior: independent groups
        # are requested concurrently instead of serially per row.
        if grp_requests:
            with ThreadPoolExecutor(
                max_workers=min(8, len(grp_requests))
            ) as executor:
                futures = {
                    req.parent_id: executor.submit(
                        self._fetch_versions_page_base,
                        req.page,
                        req.page_size,
                        req.sort_key,
                        req.descending,
                        req.parent_id,
                    )
                    for req in grp_requests
                }
                for parent_id, future in futures.items():
                    result[parent_id] = future.result()

        # -- Hierarchy fetches -------------------------------------------
        if not batch_requests:
            return self._enrich_batch_result(result)

        for req in batch_requests:
            if req.parent_id is None:
                result[req.parent_id] = self._fetch_versions_page_base(
                    req.page,
                    req.page_size,
                    req.sort_key,
                    req.descending,
                    req.parent_id,
                )
                continue

            parent_id = req.parent_id
            sort_by = get_sort_by(req.sort_key)

            page_key = self._page_key(parent_id, sort_by, req.descending)
            cursor = self._get_page_cursor(page_key, req.page)
            if cursor is None:
                result[parent_id] = []
                continue

            query_folder_ids = [parent_id]
            edges, page_info = self._get_versions_page(
                self._current_project,
                None,
                req.page_size,
                cursor=cursor,
                sort_by=sort_by,
                descending=req.descending,
                include_folder_children=self._include_folder_children,
                folder_ids=query_folder_ids,
                **self._version_query_kwargs(query_filters),
            )

            version_rows = [
                self._transform_version_edge(e)
                for e in edges
            ]
            folder_rows = (
                self._get_child_folder_rows(parent_id)
                if req.page == 0 and not self._include_folder_children
                else []
            )

            self._store_next_page_cursor(
                page_key, req.page, cursor, page_info, req.descending
            )

            result[parent_id] = folder_rows + version_rows

        return self._enrich_batch_result(result)

    def fetch_projects(self) -> list[dict[str, Any]]:
        """Fetch all projects using GraphQL.

        Returns:
            List of project dicts with at least ``name``, ``active``,
            ``library`` and ``data`` keys.
        """
        api = ayon_api.get_server_api_connection()
        query = projects_graphql_query({"name", "active", "library", "data"})
        projects: list[dict[str, Any]] = []
        for parsed_data in query.continuous_query(api):  # type: ignore
            for project in parsed_data["projects"]:
                project_data = project["data"]
                if project_data is None:
                    project["data"] = {}
                elif isinstance(project_data, str):
                    project["data"] = json.loads(project_data)
                projects.append(project)
        return projects

    def get_action_items(
        self,
        project_name: str,
        entity_ids: list[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        """Return action items for the given entity selection.

        Delegates to the main loader controller when one was provided at
        construction time.  Returns an empty list when no loader
        controller is available.

        Args:
            project_name: AYON project name.
            entity_ids: Selected entity IDs, in view order.
            entity_type: Entity type string (e.g. ``"version"``).
            loaders_grouping: Whether the items of a loader that loads
                per representation are grouped under the loader label,
                with the representation name as item label.

        Returns:
            List of :class:`ActionItem` objects.
        """
        return self._loader_controller.get_action_items(
            project_name, entity_ids, entity_type, loaders_grouping
        )

    def warm_up_action_items(self, project_name: str) -> None:
        """Discover action plugins for a project, main thread only.

        Args:
            project_name: AYON project name.
        """
        self._loader_controller.warm_up_action_items(project_name)

    def prefetch_version_action_contexts(
        self, project_name: str, version_ids: set[str]
    ) -> None:
        """Cache data for version action items, background thread safe.

        Args:
            project_name: AYON project name.
            version_ids: Selected version ids.
        """
        self._loader_controller.prefetch_version_action_contexts(
            project_name, version_ids
        )

    def trigger_default_action(
        self,
        project_name: str,
        version_id: str,
        trigger: DefaultActionTrigger,
    ) -> bool:
        """Trigger the action set in settings for a double click or space bar.

        Args:
            project_name: AYON project name.
            version_id: Version id the user double clicked or pressed
                space bar on.
            trigger: What the user did.

        Returns:
            False if no action is set for the trigger.
        """
        return self._loader_controller.trigger_default_action(
            project_name, version_id, trigger
        )

    def get_representation_items(
        self,
        project_name: str,
        version_ids: list[str],
    ) -> list[Any]:
        """Return representation items for the given version ids.

        Delegates to the main loader controller when one was provided at
        construction time.  Returns an empty list when no loader
        controller is available.

        Args:
            project_name: AYON project name.
            version_ids: List of version IDs to query.

        Returns:
            List of :class:`~ayon_core.tools.browser.abstract.RepreItem`
            objects.
        """
        return self._loader_controller.get_representation_items(
            project_name, version_ids
        )

    def get_product_groups_info(
        self, project_name: str, product_ids: set[str]
    ) -> ProductGroupsInfo:
        """Return product group names related to the given products.

        Args:
            project_name: AYON project name.
            product_ids: Selected product ids.

        Returns:
            Group names of the products and group names available in
            their folders.
        """
        return self._loader_controller.get_product_groups_info(
            project_name, product_ids
        )

    def can_change_products_group(self, project_name: str) -> bool:
        """Return whether the user may write the product group attribute.

        Args:
            project_name: AYON project name.
        """
        return self._loader_controller.can_change_products_group(
            project_name
        )

    def change_products_group(
        self, project_name: str, product_ids: set[str], group_name: str
    ) -> None:
        """Change the product group of the given products.

        :attr:`products_group_changed` is emitted once it changed.

        Args:
            project_name: AYON project name.
            product_ids: Product ids to change the group for.
            group_name: Group name to set, empty string to ungroup.
        """
        self._loader_controller.change_products_group(
            project_name, product_ids, group_name
        )

    def _on_products_group_changed(self, event: Any) -> None:
        """Mark loaded rows outdated when a product group changed."""
        if event["project_name"] != self._current_project:
            return
        self._reset_pagination()
        self.products_group_changed.emit()

    def _get_column_context(self) -> BrowserColumnContext:
        """Return an immutable state snapshot for column providers."""
        filters = tuple(
            BrowserFilter(
                key=key,
                values=tuple(values),
                use_substring=use_substring,
                exclude=exclude,
            )
            for key, values, use_substring, exclude in (
                self._query_filter_criteria
            )
        )
        return BrowserColumnContext(
            project_name=self._current_project or None,
            category=self._current_category,
            selected_folder_ids=tuple(self._selected_folder_ids),
            selected_task_ids=tuple(self._selected_task_ids),
            enabled_column_keys=frozenset(
                self._requested_column_keys or set()
            ),
            active_filters=filters,
            group_by_key=self._group_by_key,
            include_folder_children=self._include_folder_children,
        )

    def _enrich_batch_result(
        self,
        result: dict[str | None, list[dict[str, Any]]],
    ) -> dict[str | None, list[dict[str, Any]]]:
        """Enrich all rows from a batch in one provider call."""
        rows = [
            row
            for page_rows in result.values()
            for row in page_rows
        ]
        self._column_manager.enrich_rows(
            self._get_column_context(),
            rows,
        )
        return result

    def trigger_action_item(
        self,
        identifier: str,
        project_name: str,
        selected_ids: list[str],
        selected_entity_type: str,
        data: dict[str, Any] | None,
        options: dict[str, Any],
        form_values: dict[str, Any],
        alternative_identifier: str | None,
    ) -> None:
        """Trigger an action item by identifier.

        Delegates to the main loader controller when one was provided at
        construction time.  Does nothing when no loader controller is
        available.

        Args:
            identifier: Action plugin identifier.
            project_name: AYON project name.
            selected_ids: Selected entity IDs, in view order.
            selected_entity_type: Entity type string (e.g. ``"version"``).
            data: Optional action-specific payload.
            options: Loader option values.
            form_values: Form values returned by the action dialog.
            alternative_identifier: Identifier of alternative launch used to
                launch the action.
        """
        self._loader_controller.trigger_action_item(
            identifier=identifier,
            project_name=project_name,
            selected_ids=selected_ids,
            selected_entity_type=selected_entity_type,
            data=data,
            options=options,
            form_values=form_values,
            alternative_identifier=alternative_identifier,
        )

    # ------------------------------------------------------------------
    # Private methods
    # ------------------------------------------------------------------

    def _reset_pagination(self) -> None:
        """Drop all pagination state.

        Bumping the generation makes any fetch that is still running in
        a worker thread store its cursor under a key nobody reads again.
        """
        self._pagination_generation += 1
        self._page_cursors = {}
        self._group_counts_cache = {}

    def _fetch_root_folders(
        self, selected_folder_ids: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """Fetch folders to use as tree root rows.

        When *selected_folder_ids* is a non-empty list, those folders
        are returned as the root rows so the table shows them expanded.
        Otherwise, all top-level folders (depth 1) are returned
        collapsed.

        Args:
            selected_folder_ids: IDs of the folders currently selected
                in the slicer tree, or ``None``/empty list for the
                default root view.

        Returns:
            List of row dicts with ``has_children=True`` so the table
            model renders them as expandable nodes.
        """
        _fields = {
            "id", "name", "label", "folderType", "hasChildren", "allAttrib"
        }
        if selected_folder_ids:
            folders = list(
                ayon_api.get_folders(
                    self._current_project,
                    folder_ids=selected_folder_ids,
                    fields=_fields,
                )
            )
        else:
            folders = list(
                ayon_api.get_folders(
                    self._current_project,
                    parent_ids=[None],  # type: ignore[list-item]
                    fields=_fields,
                )
            )
        return [self._build_folder_row(f) for f in folders]

    def _get_child_folder_rows(self, parent_id: str) -> list[dict[str, Any]]:
        """Fetch direct sub-folders of *parent_id* as table rows.

        Args:
            parent_id: Folder ID whose immediate children should be
                returned.

        Returns:
            List of row dicts built by :meth:`_build_folder_row`.
        """
        folders = ayon_api.get_folders(
            self._current_project,
            parent_ids=[parent_id],
            fields={
                "id", "name", "label", "folderType", "hasChildren",
                "allAttrib",
            },
        )
        return [
            self._build_folder_row(f)
            for f in sorted(folders, key=_folder_sort_key)
        ]

    def _build_folder_row(self, folder: dict[str, Any]) -> dict[str, Any]:
        """Build a table row dict from a folder entity.

        Args:
            folder: Folder entity dict from ``ayon_api.get_folders``.

        Returns:
            Row dict compatible with
            :class:`~ayon_ui_qt.components.table_model.PaginatedTableModel`.
        """
        folder_type = folder.get("folderType", "")
        label = folder.get("label") or folder.get("name", "")
        icon = self._pinfo("folderTypes", folder_type, "icon", "folder")
        row = dict(EMPTY_ROW)
        row.update(
            {
                "id": folder.get("id", ""),
                "has_children": True,
                "product/version": label,
                "product/version__icon": icon,
                "folderName": label,
                "folderName__icon": icon,
                "folderName__icon_color": self._pinfo(
                    "folderTypes", folder_type, "color"
                ),
                "folderId": folder.get("id", ""),
                "project_name": self._current_project,
                "entityType": "Folder",
                "entityType__icon": "folder",
            }
        )
        row.update(self._boolean_attr_defaults.get("folder", {}))
        for name, value in self._decode_attributes(
            folder.get("allAttrib")
        ).items():
            row[f"attr:folder:{name}"] = value
        return row

    # -- Group-by helpers ------------------------------------------------

    def _build_group_header_row(
        self,
        group_option: GroupByOption,
        value: str,
        icon: str = "",
        color: str | None = None,
        label: str | None = None,
        product_type: str | None = None,
        product_base_type: str = "",
        featured_version: dict[str, Any] | None = None,
        num_versions: int | None = None,
        product_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build an expandable group-header row.

        Args:
            group_option: Group-by axis.
            value: The specific group value (e.g. ``"In Progress"``, or
                the product name for the product axis). Stored in the row
                ``id`` and used as the display label when *label* is not
                provided.
            icon: Material icon name for the tree cell.
            color: Optional colour hint for the status/type badge.
            label: Optional display label. When provided, used for the
                ``"product/version"`` column instead of *value*.
            product_type: Optional product type string, required when
                *featured_version* is provided.
            product_base_type: Optional base type of *product_type*,
                which is what carries the icon and color.
            featured_version: Optional dict representing the featured
                version.
            num_versions: Number of versions in the group, or ``None``
                when the count source is unavailable.
            product_ids: Ids of the products in a product-axis group.
                A group of a single product stands for that product.

        Returns:
            Row dict containing the authoritative child count and an id
            of the form ``"grp:<group_type.value>:<value>"``.
        """
        display_label = label if label is not None else value
        row = dict(EMPTY_ROW)
        # None means filtered statistics were unavailable, not that the
        # group is empty, so keep it expandable for lazy child discovery.
        row.update(
            {
                "id": f"grp:{group_option.key}:{value}",
                "has_children": num_versions is None or num_versions > 0,
                "child_count": num_versions,
                "thumb": display_label,
                "product/version": display_label,
                "product/version__icon": icon or "label",
                "entityType": group_option.label,
                "entityType__icon": group_option.icon,
                "project_name": self._current_project,
            }
        )
        if product_ids:
            # Lets providers that only know representation-level state
            # (e.g. In Scene) resolve "any version of these products".
            row["_product_ids"] = list(product_ids)
            if len(product_ids) == 1:
                # The header stands for this one product (and its
                # featured version), see '_is_versions_group_row'.
                row["_product_id"] = product_ids[0]
        if color:
            row["product/version__icon_color"] = color
        if featured_version:
            assert product_type is not None, (
                "product_type is required when featured_version is provided"
            )
            row["thumbnailId"] = featured_version.get("thumbnailId", "")
            row["_version_id"] = featured_version.get("id", "")
            # The featured "hero" is the regular version the hero version
            # was made from, but acting on it must use the hero version.
            if featured_version.get("featuredVersionType") == "hero":
                hero_version_id = featured_version.get("heroVersionId")
                if hero_version_id:
                    row["_action_version_id"] = hero_version_id
            row["status"] = featured_version.get("status", "")
            row["status__icon"] = self._pinfo(
                "statuses", row["status"], "icon", ""
            )
            row["status__color"] = self._pinfo(
                "statuses", row["status"], "color", ""
            )
            row["status__short"] = self._pinfo(
                "statuses", row["status"], "shortName", ""
            )
            icon, icon_color = self._product_appearance(
                product_type, product_base_type
            )
            row["productType"] = product_type
            row["productType__icon"] = icon
            row["productType__icon_color"] = icon_color
            row["productBaseType"] = product_base_type or product_type
            row["productBaseType__icon"] = icon
            row["productBaseType__icon_color"] = icon_color
            if product_ids and len(product_ids) > 1:
                row["folderName"] = f"{len(product_ids)} folders"
            else:
                row["folderName"] = (
                    featured_version.get("parents", ["", ""])[-2]
                )
            row["author"] = featured_version.get("author", "")
            row["author__label"] = self._user_full_names.get(
                row["author"], row["author"]
            )
            v_str = (
                f"({num_versions} versions)"
                if num_versions is not None
                else ""
            )
            row["version"] = (
                f"{featured_version.get('name', '')} {v_str}".strip()
            )
            row["productName"] = featured_version.get("parents", [""])[-1]
            row["createdAt"] = featured_version.get("createdAt", "")
            row["createdAt__tooltip"] = _timestamp_to_date(row["createdAt"])
            row["updatedAt"] = featured_version.get("updatedAt", "")
            row["updatedAt__tooltip"] = _timestamp_to_date(row["updatedAt"])
        return row

    def _fetch_group_headers(
        self,
        sort_by: str | None = None,
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        """Dispatch to the appropriate group-header fetcher.

        Args:
            sort_by: Versions ``sortBy`` value of the table's sort, used
                for group headers that are entities (products).
            descending: Whether the table is sorted descending.

        Returns:
            List of expandable group-header rows.
        """
        inventory_counts = self._get_group_inventory_counts(self.group_by)
        filtered_counts = self._get_cached_group_counts(self.group_by)
        total: int | None = None
        if filtered_counts is None:
            group_counts = inventory_counts or None
            if (
                group_counts
                and self.group_by.source == GroupBySource.ATTRIBUTE
                and self.group_by.attribute_scope != "version"
            ):
                # Grouping metadata of a product attribute counts
                # products, not versions. Keep the values but leave the
                # version counts unknown.
                return self._fetch_attribute_group_headers(
                    self.group_by, None, values=list(group_counts)
                )
        else:
            group_counts = {
                value: filtered_counts.counts.get(value, 0)
                for value in inventory_counts
            }
            group_counts.update(filtered_counts.counts)
            total = filtered_counts.total
        if self.group_by_key == GROUP_BY_STATUS_KEY:
            rows = self._fetch_simple_group_headers(
                "statuses", GROUP_BY_STATUS_KEY, "circle", group_counts
            )
        elif self.group_by_key == GROUP_BY_PRODUCT_TYPE_KEY:
            rows = self._fetch_simple_group_headers(
                "productTypes",
                GROUP_BY_PRODUCT_TYPE_KEY,
                "category",
                group_counts,
                appearance_category="productBaseTypes",
            )
        elif self.group_by_key == GROUP_BY_PRODUCT_KEY:
            rows = self._fetch_product_group_headers(
                group_counts, sort_by, descending
            )
        elif self.group_by_key == GROUP_BY_TAGS_KEY:
            rows = self._fetch_simple_group_headers(
                "tags", GROUP_BY_TAGS_KEY, "label", group_counts
            )
        elif self.group_by_key == GROUP_BY_TASK_TYPE_KEY:
            rows = self._fetch_simple_group_headers(
                "taskTypes",
                GROUP_BY_TASK_TYPE_KEY,
                "category",
                group_counts,
            )
        elif self.group_by.source == GroupBySource.ATTRIBUTE:
            rows = self._fetch_attribute_group_headers(
                self.group_by,
                group_counts,
                num_ungrouped=(
                    filtered_counts.ungrouped
                    if filtered_counts is not None
                    else None
                ),
            )
        else:
            self.log.warning("Unknown group-by key: %s", self.group_by_key)
            return []

        if total is None:
            # Without statistics only the grouped versions are known.
            total = sum(group_counts.values()) if group_counts else 0
        for row in rows:
            count = row.get("child_count")
            if count is not None:
                row["group_percentage"] = (
                    int(count / total * 100 + 0.5) if total else 0
                )
        return rows

    def _get_cached_group_counts(
        self,
        group_option: GroupByOption,
    ) -> _GroupCounts | None:
        """Return filtered counts, reusing them while the filters hold.

        Unavailable statistics (``None``) are not cached, so they are
        retried on the next fetch.
        """
        cache_key = (self._pagination_generation, group_option.key)
        group_counts = self._group_counts_cache.get(cache_key)
        if group_counts is None:
            group_counts = self._get_group_counts(group_option)
            if group_counts is not None:
                self._group_counts_cache[cache_key] = group_counts
        return group_counts

    def _get_group_counts(
        self,
        group_option: GroupByOption,
    ) -> _GroupCounts | None:
        """Return filtered counts, or ``None`` when stats are unavailable."""
        target_field = {
            GROUP_BY_PRODUCT_KEY: "product_id",
            GROUP_BY_STATUS_KEY: "status",
            GROUP_BY_PRODUCT_TYPE_KEY: "product_type",
            GROUP_BY_TAGS_KEY: "tags",
            GROUP_BY_TASK_TYPE_KEY: "task_type",
        }.get(group_option.key)
        is_product_attribute = (
            group_option.source == GroupBySource.ATTRIBUTE
            and group_option.attribute_scope == "product"
        )
        if is_product_attribute:
            # Product columns are exposed to the statistics with the
            # ``_product_`` prefix once the query selects the product.
            target_field = f"_product_attrib.{group_option.attribute_name}"
        elif group_option.source == GroupBySource.ATTRIBUTE:
            target_field = f"attrib.{group_option.attribute_name}"
        if not target_field:
            return _GroupCounts({})

        # TODO: Backwards compatibility for AYON server < 1.15.5.
        #   Remove this once 1.15.5 is the minimum supported server.
        # Servers up to 1.15.4 can't calculate statistics, the groups
        # then show the grouping metadata instead.
        if not self._server_supports(
            server_supports_version_statistics, "version statistics"
        ):
            return None

        query_filters = self._get_query_filters()
        version_ids = query_filters["version_ids"]
        folder_ids: list[str] | None = self._selected_folder_ids or None

        con = ayon_api.get_server_api_connection()
        if not con:
            raise RuntimeError("No server connection")

        variables = {
            "projectName": self._current_project,
            "versionFilter": query_filters["version_filter"],
            "productFilter": query_filters["product_filter"],
            "taskFilter": query_filters["task_filter"],
            "folderFilter": query_filters["folder_filter"],
            "folderIds": folder_ids,
            "versionIds": version_ids,
            "includeFolderChildren": self._include_folder_children,
            "featuredOnly": query_filters["featured_only"],
            "latestPerFolder": (
                self._latest_per_folder
                and group_option.key != GROUP_BY_PRODUCT_KEY
            ),
            "hasReviewables": query_filters["has_reviewables"],
            "search": query_filters["search"],
            "representationFilter": query_filters["representation_filter"],
            "targets": [{
                "field": target_field,
                "aggregations": [
                    "DISTRIBUTION",
                    "FILLED",
                    "NOT_FILLED",
                ],
            }],
        }
        response = con.query_graphql(
            get_version_group_counts_query(
                include_product=is_product_attribute
            ),
            variables,
        )
        if response.errors:
            if is_product_attribute:
                # Counting versions by a product field depends on how the
                # server builds its statistics, fall back to metadata.
                self.log.warning(
                    "Version group statistics for %r failed: %s. "
                    "Falling back to grouping metadata.",
                    target_field,
                    response.errors,
                )
                return None
            raise RuntimeError(response.errors)

        versions = response.data["data"]["project"]["versions"]
        column_name = target_field.replace(".", "_")
        column_name_parts = column_name.split("_")
        camel_column_name = column_name_parts[0] + "".join(
            part.title() for part in column_name_parts[1:]
        )
        expected_column_names = {column_name, camel_column_name}
        if target_field in {"product_type", "task_type"}:
            expected_column_names.add("subType")
        stats = next(
            (
                item
                for item in versions.get("fieldStats") or []
                if (
                    item.get("columnName")
                    or item.get("column_name")
                ) in expected_column_names
            ),
            None,
        )
        if stats is None:
            self.log.warning(
                "Version group statistics did not return field %r. "
                "Falling back to grouping metadata.",
                column_name,
            )
            return None

        distribution = stats.get("distribution") or []
        if isinstance(distribution, str):
            distribution = json.loads(distribution)
        if (
            not distribution
            and stats.get("valueFilledCount") is None
            and stats.get("valueNotFilledCount") is None
        ):
            self.log.warning(
                "Version group statistics for %r were incomplete. "
                "Falling back to grouping metadata.",
                column_name,
            )
            return None

        output: dict[str, int] = {}
        for item in distribution:
            count = int(item.get("count") or 0)
            raw_value = item.get("value")
            values = (
                raw_value
                if isinstance(raw_value, list)
                else [raw_value]
            )
            for value in values:
                if value is not None:
                    key = (
                        _normalize_entity_id(value)
                        if group_option.key == GROUP_BY_PRODUCT_KEY
                        else str(value)
                    )
                    output[key] = output.get(key, 0) + count

        # Every matching version is either filled or not filled, so the
        # two add up to all versions matching the filters - including
        # those without a group value (and not double counting versions
        # in multiple groups, e.g. with several tags).
        filled = stats.get("valueFilledCount")
        not_filled = stats.get("valueNotFilledCount")
        total = (
            int(filled) + int(not_filled)
            if filled is not None and not_filled is not None
            else None
        )
        return _GroupCounts(
            output,
            total,
            int(not_filled) if not_filled is not None else None,
        )

    def _get_group_inventory_counts(
        self,
        group_option: GroupByOption,
    ) -> dict[str, int]:
        """Return broad group counts used when filtered stats are absent."""
        endpoint = {
            GROUP_BY_STATUS_KEY: "grouping/version/status",
            GROUP_BY_PRODUCT_TYPE_KEY: "grouping/version/productType",
            GROUP_BY_TAGS_KEY: "grouping/version/tags",
            GROUP_BY_TASK_TYPE_KEY: "grouping/task/taskType",
        }.get(group_option.key)
        if group_option.source == GroupBySource.ATTRIBUTE:
            endpoint = (
                f"grouping/{group_option.attribute_scope}/"
                f"attrib.{group_option.attribute_name}"
            )
        if not endpoint:
            return {}

        payload = ayon_api.get(
            f"projects/{self._current_project}/{endpoint}",
            empty=True,
        )
        output: dict[str, int] = {}
        for item in (payload.data or {}).get("groups", []):
            value = item.get("value")
            if value is None:
                continue
            output[str(value)] = int(item.get("count") or 0)
        return output

    def _group_values(
        self,
        category: str,
        group_counts: dict[str, int] | None,
    ) -> list[str]:
        """Return configured values plus any values found by statistics."""
        values = list(
            self._project_info.get("by_name", {}).get(category, {})
        )
        values.extend(
            sorted(set(group_counts or {}) - set(values), key=str.casefold)
        )
        if self._hide_empty_groups and group_counts is not None:
            values = [
                value for value in values if group_counts.get(value, 0) > 0
            ]
        return values

    def _fetch_simple_group_headers(
        self,
        category: str,
        group_by_key: str,
        default_icon: str,
        group_counts: dict[str, int] | None,
        appearance_category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return group rows for a plain project-info-backed category.

        Covers the group-by axes whose values, icons and colors all come
        straight from project info (statuses, product types, tags, task
        types) with filter-aware version counts.

        Args:
            category: Project-info category the group values come from.
            group_by_key: Group-by axis being built.
            default_icon: Icon for values with no appearance.
            group_counts: Filter-aware version counts per value.
            appearance_category: Category to read the icon and color
                from, when it differs from the one holding the values.
                Product types keep their appearance on the base types.
        """
        values = self._group_values(category, group_counts)
        style_category = appearance_category or category
        return [
            self._build_group_header_row(
                self._group_by_options[group_by_key],
                value,
                icon=self._pinfo(
                    style_category, value, "icon", default_icon
                ),
                color=self._pinfo(style_category, value, "color"),
                num_versions=(
                    group_counts.get(value, 0)
                    if group_counts is not None
                    else None
                ),
            )
            for value in values
        ]

    def _fetch_attribute_group_headers(
        self,
        group_option: GroupByOption,
        group_counts: dict[str, int] | None,
        values: list[str] | None = None,
        num_ungrouped: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return attribute rows with filter-aware version counts.

        Versions without a value are listed ungrouped at the root (see
        '_build_ungrouped_filter') or, when they should not be, get a
        group of their own after the value groups.

        Args:
            group_option: Attribute group-by axis.
            group_counts: Filter-aware version counts per value, or
                ``None`` when unknown.
            values: Group values to use when *group_counts* is ``None``.
            num_ungrouped: Number of versions without a value, or
                ``None`` when unknown.
        """
        attr_name = group_option.attribute_name
        if not attr_name:
            return []

        values = sorted(
            (value for value in group_counts or values or () if value),
            key=str.casefold,
        )
        if self._hide_empty_groups and group_counts is not None:
            values = [
                value for value in values if group_counts.get(value, 0) > 0
            ]
        rows = [
            self._build_group_header_row(
                group_option,
                value,
                num_versions=(
                    group_counts.get(value, 0)
                    if group_counts is not None
                    else None
                ),
            )
            for value in values
        ]
        if not self.ungroups_empty_values and not (
            self._hide_empty_groups and num_ungrouped == 0
        ):
            row = self._build_group_header_row(
                group_option,
                "",
                icon="label_off",
                label=f"No {group_option.label}",
                num_versions=num_ungrouped,
            )
            # No value part, see '_parse_group_id'.
            row["id"] = f"grp:{group_option.key}"
            rows.append(row)
        return rows

    def _get_products_page(
        self,
        project_name: str,
        folder_id: str | None,
        page_size: int,
        cursor: str | None = None,
        sort_by: str | None = None,
        descending: bool = False,
        folder_ids: list[str] | None = None,
        product_filter: str = "",
        version_filter: str = "",
        task_filter: str = "",
        folder_filter: str = "",
        search: str | None = None,
        include_folder_children: bool = False,
        featured_version_order: list[str] | None = None,
        with_latest_version: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Fetch a single page of products via GraphQL.

        Args:
            project_name: AYON project name.
            folder_id: Filter by a single folder ID, or ``None``.
                Ignored when *folder_ids* is provided.
            page_size: Maximum number of edges to return.
            cursor: GraphQL cursor from the previous page, or ``None``
                for the first page.
            sort_by: Valid GraphQL ``sortBy`` value, or ``None``.
            descending: When ``True`` use ``last``/``before`` pagination.
            folder_ids: When provided, filters by this explicit list of
                folder IDs instead of the single *folder_id*.
            product_filter: JSON-encoded product filter string.
            version_filter: JSON-encoded version filter string.
            task_filter: JSON-encoded task filter string.
            folder_filter: JSON-encoded folder filter string.
            search: Full-text product search string.
            include_folder_children: Whether to include products of
                the child folders of *folder_ids*.
            featured_version_order: Priority order used to pick the
                featured version of each product. Defaults to the
                featured version customization.
            with_latest_version: Whether to include the creation and
                update time of the latest version of each product.

        Returns:
            Tuple of (edges list, pageInfo dict).

        Raises:
            RuntimeError: If there is no server connection or the
                query returns errors.
        """
        con = ayon_api.get_server_api_connection()
        if not con:
            raise RuntimeError("No server connection")

        if folder_ids is not None:
            resolved_folder_ids: list[str] | None = folder_ids
        elif folder_id is not None:
            resolved_folder_ids = [folder_id]
        else:
            resolved_folder_ids = None

        variables: dict[str, Any] = {
            "projectName": project_name,
            "productFilter": product_filter or "",
            "versionFilter": version_filter or "",
            "taskFilter": task_filter or "",
            "folderFilter": folder_filter or "",
            "search": search,
            "includeFolderChildren": include_folder_children,
            "sortBy": sort_by,
            "folderIds": resolved_folder_ids,
            "featuredVersionOrder": (
                featured_version_order or self._featured_version_order
            ),
            "withLatestVersion": with_latest_version,
        }
        if descending:
            variables["last"] = page_size
            variables["before"] = cursor or None
        else:
            variables["first"] = page_size
            variables["after"] = cursor or None

        resp = con.query_graphql(get_products_query(), variables)
        if resp.errors:
            raise RuntimeError(resp.errors)
        payload = resp.data["data"]
        products_block = payload["project"]["products"]
        return products_block["edges"], products_block["pageInfo"]

    @staticmethod
    def _extract_product_group_data(
        edges: list[dict[str, Any]],
    ) -> list[tuple[str, str, str, str, dict[str, Any]]]:
        """Transform raw product edges into structured tuples.

        Args:
            edges: List of GraphQL product edges from
                :meth:`_get_products_page`.

        Returns:
            List of ``(product_id, product_name, product_type,
            product_base_type, featured_version)`` tuples.
        """
        result: list[tuple[str, str, str, str, dict[str, Any]]] = []
        for edge in edges:
            node = edge.get("node", {})
            product_id = _normalize_entity_id(node.get("id", ""))
            product_name = node.get("name", "")
            product_type = node.get("productType", "")
            product_base_type = node.get("productBaseType") or ""
            featured_version = node.get("featuredVersion", {})
            if product_id and product_name:
                result.append(
                    (
                        product_id,
                        product_name,
                        product_type,
                        product_base_type,
                        featured_version,
                    )
                )
        return result

    def _fetch_product_group_headers(
        self,
        group_counts: dict[str, int] | None,
        sort_by: str | None = None,
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        """Return one expandable row per product name in the current scope.

        Fetches products via :meth:`_get_products_page`, extracts
        structured tuples via :meth:`_extract_product_group_data`, then
        builds group-header rows using the product name as the group
        value. Products of the same name in different folders (e.g. with
        multiple folders selected) share one row, the ids of its products
        are stored for :meth:`_get_group_versions_filter`.

        The products are sorted by the table's sort column, like the
        frontend's Products page. Columns products cannot be sorted by
        fall back to the product path, ascending. Sorted by creation or
        update time, the rows follow the latest version of their
        products. Servers that can't sort products by it return the
        times with the products and the rows are sorted here.

        Args:
            group_counts: Version count per product ID, or ``None``.
            sort_by: Versions ``sortBy`` value of the table's sort.
            descending: Whether the table is sorted descending.

        Returns:
            List of expandable group-header rows keyed by product name.
        """
        folder_ids = self._selected_folder_ids or None
        query_filters = self._get_query_filters()
        all_edges: list[dict[str, Any]] = []
        cursor: str | None = None
        product_sort_by = get_product_sort_by(sort_by)
        # TODO: Backwards compatibility for AYON server < 1.17.10.
        #   Remove this once 1.17.10 is the minimum supported server.
        sort_by_latest_version = (
            product_sort_by is None and sort_by in ("createdAt", "updatedAt")
        )
        products_descending = descending
        if product_sort_by is None:
            product_sort_by = "path"
            products_descending = False

        for _page in range(_MAX_GROUP_PAGES):
            edges, page_info = self._get_products_page(
                self._current_project,
                folder_id=None,
                page_size=1000,
                cursor=cursor,
                sort_by=product_sort_by,
                descending=products_descending,
                folder_ids=folder_ids,
                product_filter=query_filters["product_filter"],
                version_filter=(
                    query_filters["version_filter"]
                    if self._hide_empty_groups
                    else ""
                ),
                task_filter=(
                    query_filters["task_filter"]
                    if self._hide_empty_groups
                    else ""
                ),
                folder_filter=query_filters["folder_filter"],
                search=query_filters["search"],
                include_folder_children=self._include_folder_children,
                featured_version_order=query_filters["featured_types"],
                with_latest_version=sort_by_latest_version,
            )
            all_edges.extend(edges)

            # See _page_cursor: descending pages continue from endCursor.
            has_more, cursor = self._page_cursor(
                page_info, products_descending
            )
            if not has_more:
                break
            if not cursor:
                break
        else:
            self.log.warning(
                "Product group pagination reached the safety"
                " limit of %d pages (%d products fetched)."
                " Results may be incomplete.",
                _MAX_GROUP_PAGES,
                len(all_edges),
            )

        product_data = self._extract_product_group_data(all_edges)
        # Keep first-seen product order while dropping duplicates.
        seen_product_ids: set[str] = set()
        unique_product_data: list[
            tuple[str, str, str, str, dict[str, Any]]
        ] = []
        for item in product_data:
            product_id = item[0]
            if product_id in seen_product_ids:
                continue
            seen_product_ids.add(product_id)
            unique_product_data.append(item)

        if self._hide_empty_groups and group_counts is not None:
            unique_product_data = [
                item
                for item in unique_product_data
                if group_counts.get(item[0], 0) > 0
            ]

        if sort_by_latest_version:
            latest_version_times: dict[str, str] = {}
            for edge in all_edges:
                node = edge.get("node", {})
                latest_version = node.get("latestVersion") or {}
                product_id = _normalize_entity_id(node.get("id", ""))
                latest_version_times[product_id] = (
                    latest_version.get(sort_by) or ""
                )
            # Timestamps of one field share the format, so they sort as
            #   strings.
            unique_product_data.sort(
                key=lambda item: latest_version_times[item[0]],
                reverse=descending,
            )

        # Products of the same name in different folders share one group,
        #   represented by the first of them in the sort order.
        product_data_by_name: dict[
            str, list[tuple[str, str, str, str, dict[str, Any]]]
        ] = {}
        for item in unique_product_data:
            product_data_by_name.setdefault(item[1], []).append(item)

        if sort_by in ("createdAt", "updatedAt") and not descending:
            # A group sorts by the time of its newest product, its last
            #   product in ascending order.
            positions = {
                item[0]: idx for idx, item in enumerate(unique_product_data)
            }
            product_data_by_name = dict(sorted(
                product_data_by_name.items(),
                key=lambda name_items: positions[name_items[1][-1][0]],
            ))

        self._product_ids_by_group_name = {
            p_name: [item[0] for item in items]
            for p_name, items in product_data_by_name.items()
        }

        rows = []
        for p_name, items in product_data_by_name.items():
            _, _, p_type, p_base_type, featured_v = items[0]
            product_ids = [item[0] for item in items]
            icon, color = self._product_appearance(
                p_type, p_base_type, "view_in_ar"
            )
            num_versions = None
            if group_counts is not None:
                num_versions = sum(
                    group_counts.get(p_id, 0) for p_id in product_ids
                )
            rows.append(self._build_group_header_row(
                self._group_by_options[GROUP_BY_PRODUCT_KEY],
                value=p_name,
                icon=icon,
                color=color,
                product_type=p_type,
                product_base_type=p_base_type,
                featured_version=featured_v,
                num_versions=num_versions,
                product_ids=product_ids,
            ))
        return rows

    @staticmethod
    def _parse_group_id(group_id: str) -> tuple[str, str | None]:
        """Parse a group header id into (group_type, group_value).

        Attribute group keys hold a colon themselves (``"attr:<name>"``
        or ``"product_attr:<name>"``), so their ids are
        ``"grp:attr:<name>:<value>"``. The group of versions without a
        value has no value part at all, ``"grp:attr:<name>"``, so it can
        not collide with a value (not even an empty string).

        Args:
            group_id: String in the form ``"grp:<type>:<value>"``.

        Returns:
            Tuple of ``(group_type, group_value)``. The value is ``None``
            for the group of versions without a value.
        """
        _, group_type, group_value = group_id.split(":", 2)
        if group_type in ATTRIBUTE_GROUP_PREFIXES.values():
            attribute_name, sep, group_value = group_value.partition(":")
            group_type = f"{group_type}:{attribute_name}"
            if not sep:
                return group_type, None
        return group_type, group_value

    def _get_group_versions_filter(
        self, group_id: str
    ) -> _GroupVersionsFilter | None:
        """Return the query arguments listing the versions of a group.

        Args:
            group_id: Group header id, see :meth:`_parse_group_id`.

        Returns:
            Arguments narrowing the versions to the group, or ``None``
            when the group can not hold any versions.
        """
        group_key, group_value = self._parse_group_id(group_id)
        if group_value is None:
            # The group of versions without a value.
            group_option = self._group_by_options.get(group_key)
            if group_option is None:
                return None
            empty_filters = self._build_ungrouped_filter(group_option)
            if empty_filters is None:
                return None
            version_filter, product_filter = empty_filters
            return _GroupVersionsFilter(version_filter, product_filter)
        if group_key == GROUP_BY_PRODUCT_KEY:
            product_ids = self._product_ids_by_group_name.get(group_value)
            if not product_ids:
                return None
            return _GroupVersionsFilter(product_ids=list(product_ids))
        version_filter, product_filter = self._build_version_filter(
            group_key, group_value
        )
        return _GroupVersionsFilter(version_filter, product_filter)

    def get_group_version_ids(self, group_id: str) -> list[str]:
        """Return the ids of all versions listed under a group header.

        Queries only the ids, with the filters used when expanding the
        group, so these are the versions the group shows expanded. When
        a column provider's filter is active, the provider is asked for
        its values to apply that filter too. If such a provider needs
        more fields than the id, full version rows are queried instead.

        Args:
            group_id: Group header id, see :meth:`_parse_group_id`.

        Returns:
            Version ids of the group.

        Raises:
            RuntimeError: If there is no server connection or the
                query returns errors.
        """
        project_name = self._current_project
        if not project_name or not self._selected_folder_ids:
            return []
        group_filter = self._get_group_versions_filter(group_id)
        if group_filter is None:
            return []

        con = ayon_api.get_server_api_connection()
        if not con:
            raise RuntimeError("No server connection")

        query_filters = self._get_query_filters()
        query_kwargs = self._version_query_kwargs(
            query_filters,
            self._merge_query_filters(
                query_filters["version_filter"],
                group_filter.version_filter,
            ),
            self._merge_query_filters(
                query_filters["product_filter"],
                group_filter.product_filter,
            ),
        )
        variables: dict[str, Any] = {
            "projectName": project_name,
            "folderIds": self._selected_folder_ids,
            "includeFolderChildren": self._include_folder_children,
            "productIds": group_filter.product_ids,
            "first": _VERSION_IDS_PAGE_SIZE,
            "after": None,
            **self._version_filter_variables(**query_kwargs),
        }
        # Filters of column providers are applied client-side, so they
        #   are not part of the query. Providers are called only when one
        #   of their filters is active.
        column_context = self._get_column_context()
        filter_by_providers = bool(
            self._column_manager.get_filtering_providers(column_context)
        )
        # Providers reading row fields other than the id get full rows,
        #   like the ones of the table.
        provider_query_keys = (
            self._column_manager.get_filter_query_keys(column_context)
            if filter_by_providers
            else set()
        )
        if filter_by_providers:
            self._column_manager.prepare(column_context)
        if provider_query_keys:
            query = get_versions_query(provider_query_keys)
        else:
            query = get_version_ids_query()
        version_ids: list[str] = []
        while True:
            resp = con.query_graphql(query, variables)
            if resp.errors:
                raise RuntimeError(resp.errors)
            versions_block = resp.data["data"]["project"]["versions"]
            edges = versions_block["edges"]
            if filter_by_providers and edges:
                if provider_query_keys:
                    rows = [
                        self._transform_version_edge(edge) for edge in edges
                    ]
                else:
                    rows = [
                        {"id": edge["node"]["id"], "entityType": "Version"}
                        for edge in edges
                    ]
                rows = self._column_manager.filter_rows(column_context, rows)
                version_ids.extend(row["id"] for row in rows)
            else:
                version_ids.extend(edge["node"]["id"] for edge in edges)
            page_info = versions_block["pageInfo"]
            next_cursor = page_info["endCursor"]
            if (
                not page_info["hasNextPage"]
                or not next_cursor
                or next_cursor == variables["after"]
            ):
                break
            variables["after"] = next_cursor
        return version_ids

    def _build_version_filter(
        self,
        group_key: str,
        group_value: str,
    ) -> tuple[str, str]:
        """Build ``versionFilter`` and ``productFilter`` JSON strings.

        Handles built-in status/product-type groups and attribute groups.
        ``product`` is intentionally excluded — it passes
        ``product_ids`` directly to :meth:`_get_versions_page` in the
        expand flow and does not need a filter expression.

        Args:
            group_key: Group option key.
            group_value: The value to filter on.

        Returns:
            Tuple of ``(version_filter, product_filter)`` JSON strings.
            Either or both may be empty when no filter is needed for
            that axis.
        """
        version_filter = ""
        product_filter = ""
        if group_key == GROUP_BY_STATUS_KEY:
            version_filter = json.dumps(
                {
                    "conditions": [
                        {
                            "key": "status",
                            "value": [group_value],
                            "operator": "in",
                        },
                    ]
                }
            )
        elif group_key == GROUP_BY_PRODUCT_TYPE_KEY:
            product_filter = json.dumps(
                {
                    "conditions": [
                        {
                            "key": "productType",
                            "value": [group_value],
                            "operator": "in",
                        },
                    ]
                }
            )
        elif group_key == GROUP_BY_TAGS_KEY:
            version_filter = json.dumps(
                {
                    "conditions": [
                        {
                            "key": "tags",
                            "value": [group_value],
                            "operator": "includesany",
                        },
                    ]
                }
            )
        elif group_key == GROUP_BY_TASK_TYPE_KEY:
            version_filter = json.dumps(
                {
                    "conditions": [
                        {
                            "key": "taskType",
                            "value": [group_value],
                            "operator": "in",
                        },
                    ]
                }
            )
        elif parse_attribute_group_key(group_key) is not None:
            scope, attribute_name = parse_attribute_group_key(group_key)
            attr_type = (
                self._attributes_by_scope.get(scope, {})
                .get(attribute_name, {})
                .get("type")
            )
            typed_value: Any = group_value
            if attr_type in {"integer", "float"}:
                number = _parse_number(group_value)
                if number is not None:
                    typed_value = number
            elif attr_type == "boolean":
                typed_value = group_value.lower() in {"1", "true", "yes"}

            attribute_filter = json.dumps(
                {
                    "conditions": [
                        {
                            "key": f"attrib.{attribute_name}",
                            "value": typed_value,
                            "operator": "eq",
                        },
                    ]
                }
            )
            if scope == "product":
                product_filter = attribute_filter
            else:
                version_filter = attribute_filter
        return version_filter, product_filter

    def _build_ungrouped_filter(
        self,
        group_option: GroupByOption,
    ) -> tuple[str, str] | None:
        """Build filters matching versions without a group-by value.

        Only attribute group-by axes can have no value; those versions
        are listed ungrouped at the root, next to the group headers.

        Args:
            group_option: Group-by axis.

        Returns:
            Tuple of ``(version_filter, product_filter)`` JSON strings, or
            ``None`` when every version belongs to a group of the axis.
        """
        if group_option.source != GroupBySource.ATTRIBUTE:
            return None
        attribute_key = f"attrib.{group_option.attribute_name}"
        conditions: list[dict[str, Any]] = [
            {"key": attribute_key, "operator": "isnull"},
        ]
        attr_type = (
            self._attributes_by_scope.get(group_option.attribute_scope, {})
            .get(group_option.attribute_name, {})
            .get("type")
        )
        if attr_type == "string":
            # An empty string is no group either, see
            # '_fetch_attribute_group_headers'.
            conditions.append(
                {"key": attribute_key, "value": "", "operator": "eq"}
            )
        empty_filter = json.dumps(
            {"conditions": [{"operator": "or", "conditions": conditions}]}
        )
        if group_option.attribute_scope == "product":
            return "", empty_filter
        return empty_filter, ""

    def _is_entity_list_category(self) -> bool:
        """Return whether the slicer tree currently holds entity lists."""
        return self._current_category in ENTITY_LIST_CATEGORIES

    @staticmethod
    def _task_ids_filter(task_ids: list[str]) -> str:
        """Return a task filter keeping only the given tasks."""
        if not task_ids:
            return ""
        return json.dumps({
            "conditions": [
                {"key": "id", "operator": "in", "value": task_ids}
            ]
        })

    def fetch_entity_lists(self) -> dict[str | None, list[TreeNode]]:
        """Return the whole entity list tree of the active category.

        Used as :class:`BulkTreeModel`'s ``fetch_all`` callback: runs on
        a background thread via the shared task queue. The Lists
        category holds every entity list, Reviews only the review
        sessions - they are otherwise the same tree.

        Read-only: builds :class:`TreeNode` objects from the caches
        filled by :meth:`_ensure_entity_lists`, which runs on the main
        thread when either category is entered - always before this
        method can be reached. Worker threads therefore only read
        already-complete lists.

        Mirrors the Lists slicer of the AYON frontend: lists are nested
        in their entity list folders, folders that hold no list at any
        depth are left out, folders keep the server's order and come
        before the lists, which are sorted newest first with the
        archived ones last.

        Folder nodes use a prefixed id and can't be selected, they only
        group the lists.

        Returns:
            Mapping of parent node id (``None`` for root) to its
            children.
        """
        folders_by_id = {
            folder["id"]: folder
            for folder in self._entity_list_folders_cache
        }

        def folder_node_id(folder_id: str) -> str:
            return f"{_ENTITY_LIST_FOLDER_ID_PREFIX}{folder_id}"

        def parent_node_id(folder_id: str | None) -> str | None:
            if folder_id and folder_id in folders_by_id:
                return folder_node_id(folder_id)
            return None

        lists_by_parent: dict[str | None, list[dict[str, Any]]] = {}
        used_folder_ids: set[str] = set()
        reviews_only = (
            self._current_category == BrowserSlicerCategory.REVIEWS.value
        )
        for entity_list in self._entity_lists_cache:
            if (
                reviews_only
                and entity_list.get("entityListType") != "review-session"
            ):
                continue
            folder_id = entity_list.get("entityListFolderId")
            lists_by_parent.setdefault(
                parent_node_id(folder_id), []
            ).append(entity_list)
            # Mark the folder of the list and all folders above it as used
            while (
                folder_id in folders_by_id
                and folder_id not in used_folder_ids
            ):
                used_folder_ids.add(folder_id)
                folder_id = folders_by_id[folder_id].get("parentId")

        output: dict[str | None, list[TreeNode]] = {}
        for folder in self._entity_list_folders_cache:
            if folder["id"] not in used_folder_ids:
                continue
            data = folder.get("data") or {}
            node = TreeNode(
                id=folder_node_id(folder["id"]),
                label=folder.get("label") or "no label",
                has_children=True,
                icon=data.get("icon") or _ENTITY_LIST_FOLDER_ICON,
                icon_fill=True,
                selectable=False,
            )
            if data.get("color"):
                node.icon_color = data["color"]
            output.setdefault(
                parent_node_id(folder.get("parentId")), []
            ).append(node)

        for parent_id, entity_lists in lists_by_parent.items():
            entity_lists.sort(
                key=lambda item: (
                    bool(item.get("active", True)),
                    str(item.get("createdAt") or ""),
                ),
                reverse=True,
            )
            output.setdefault(parent_id, []).extend(
                TreeNode(
                    id=entity_list["id"],
                    label=entity_list.get("label") or "no label",
                    has_children=False,
                    icon=self._get_entity_list_icon(entity_list),
                    data=entity_list,
                )
                for entity_list in entity_lists
            )
        return output

    @staticmethod
    def _get_entity_list_icon(entity_list: dict[str, Any]) -> str:
        """Return the icon for an entity list by its type."""
        if entity_list.get("entityListType") == "review-session":
            return _REVIEW_SESSION_ICON
        return _ENTITY_LIST_TYPE_ICONS.get(
            entity_list.get("entityType") or "",
            _ENTITY_LIST_FALLBACK_ICON,
        )

    def _ensure_entity_lists(self) -> None:
        """Fetch entity lists and their folders once per project.

        Materialises the generator returned by
        :func:`ayon_api.get_entity_lists` into a plain Python list so that
        the result can be read safely by pool worker threads without the
        generator re-entrancy issue.  Must only be called from the main
        thread - :meth:`set_category` and :meth:`set_project` are the two
        entry points into the Reviews and Lists categories, and both
        qualify.
        """
        if self._entity_lists_loaded:
            return
        project = self._current_project
        fields = ayon_api.get_default_fields_for_type("entityList")
        self._entity_lists_cache = list(
            ayon_api.get_entity_lists(
                project, fields={*fields, "entityListFolderId"}
            )
        )
        self._entity_list_folders_cache = (
            self._get_entity_list_folders(project)
        )
        self._entity_lists_loaded = True
        self.log.debug(
            "Entity lists cached for project %s (%d lists, %d folders)",
            project,
            len(self._entity_lists_cache),
            len(self._entity_list_folders_cache),
        )

    def _get_entity_list_folders(
        self, project_name: str
    ) -> list[dict[str, Any]]:
        """Return the entity list folders of a project in server order.

        Returns:
            Folders with ``id``, ``label``, ``parentId`` and ``data``
            (``icon`` and ``color``).
        """
        response = ayon_api.get(
            f"projects/{project_name}/entityListFolders"
        )
        response.raise_for_status()
        return list(response.data.get("folders") or [])

    def _get_entity_list_entity_ids(
        self, list_ids: list[str]
    ) -> _ListEntityIds:
        """Return the entities contained in the given entity lists.

        Args:
            list_ids: Entity list ids, e.g. of review sessions.

        Returns:
            Ids of the listed entities by entity type.
        """
        entity_ids: dict[str, set[str]] = collections.defaultdict(set)
        # Items of lists with a different entity type can't be fetched
        #   in one call
        try:
            for list_id in list_ids:
                for entity_list in ayon_api.get_entity_lists(
                    self._current_project,
                    list_ids=[list_id],
                    fields={"items"},
                ):
                    for item in entity_list.get("items", []):
                        entity_ids[item["entityType"]].add(
                            item["entityId"]
                        )
        except Exception:  # noqa: BLE001
            # Runs in the slicer's selection callback, where e.g. an
            # unavailable server must not break the selection update.
            self.log.warning(
                "Failed to fetch the items of the selected entity lists",
                exc_info=True,
            )
            return _ListEntityIds()
        return _ListEntityIds(
            folder_ids=sorted(entity_ids["folder"]),
            task_ids=sorted(entity_ids["task"]),
            product_ids=sorted(entity_ids["product"]),
            version_ids=sorted(entity_ids["version"]),
        )

    #: Seconds for which fetched project info is reused
    _PROJECT_INFO_LIFETIME = 60

    def _get_cached_project_info(self, project_name: str) -> dict | None:
        cached = self._project_info_cache.get(project_name)
        if cached is None:
            return None
        fetch_time, data = cached
        if time.monotonic() - fetch_time > self._PROJECT_INFO_LIFETIME:
            self._project_info_cache.pop(project_name, None)
            return None
        return data

    def _on_loader_controller_reset(self) -> None:
        self._project_info_generation += 1
        self._project_info_cache.clear()
        self._project_info_requests.clear()
        # Refresh info of current project, 'set_project' is not called again
        self._request_project_info(self._current_project)

    def _request_project_info(self, project_name: str) -> None:
        if not project_name or project_name in self._project_info_requests:
            return
        self._project_info_requests.add(project_name)
        generation = self._project_info_generation
        get_task_queue().enqueue(AsyncTask(
            name="fetch_browser_project_info",
            function=lambda: self._fetch_project_info_data(project_name),
            callback=lambda data: self._on_project_info_fetched(
                generation, project_name, data
            ),
            priority=0,
            context_id=f"browser_project_info_{id(self)}",
            cancellable=False,
        ))

    def _on_project_info_fetched(
        self, generation: int, project_name: str, data: dict | None
    ) -> None:
        # Fetch started before reset
        if generation != self._project_info_generation:
            return
        self._project_info_requests.discard(project_name)
        # Fetch failed or project does not exist
        if data is None:
            return
        self._project_info_cache[project_name] = (time.monotonic(), data)
        if project_name != self._current_project:
            return
        self._apply_project_info(data)
        self.project_info_changed.emit()

    def _fetch_project_info_data(self, project_name: str) -> dict | None:
        """Fetch project info from server.

        Called in a worker thread, must not change controller state.

        Args:
            project_name: Project to query.

        Returns:
            Data for '_apply_project_info', 'None' if project was not
                found.
        """
        # Shares the projects model's cached entity instead of issuing a
        # second identical GET /projects/{name} at startup.
        project_entity = self._loader_controller.get_project_entity(
            project_name
        )
        if not project_entity:
            return None
        name = project_name
        project_info = dict(project_entity)
        config = project_entity.get("config", {})
        product_base_types = config.get("productBaseTypes", {})
        product_type_items = (
            project_entity.get("productTypes")
            or self._fetch_product_types(name)
        )
        base_type_items = _collect_product_base_types(
            product_base_types.get("definitions", []),
            product_type_items,
        )
        project_info["by_name"] = {
            "folderTypes": {
                ft["name"]: ft for ft in project_entity.get("folderTypes", [])
            },
            "taskTypes": {
                tt["name"]: tt for tt in project_entity.get("taskTypes", [])
            },
            "linkTypes": {
                lt["name"]: lt for lt in project_entity.get("linkTypes", [])
            },
            "statuses": {
                s["name"]: s for s in project_entity.get("statuses", [])
            },
            "tags": {t["name"]: t for t in project_entity.get("tags", [])},
            "productTypes": {
                t["name"]: t
                for t in product_type_items
                if t.get("name")
            },
            "productBaseTypes": base_type_items,
        }
        # Anatomy's "Default appearance" for product base types. Both maps
        # above are keyed by definition name only, so a product type the
        # anatomy does not define falls back to this - the same rule the
        # web UI applies in ``getAnatomyType``.
        product_type_default = product_base_types.get("default") or {}
        attributes_by_scope = {
            scope: ayon_api.get_attributes_for_type(scope)
            for scope in (
                "folder", "task", "product", "version", "representation"
            )
        }
        return {
            "project_info": project_info,
            "appearance_defaults": {
                "productTypes": product_type_default,
                "productBaseTypes": product_type_default,
            },
            "user_full_names": self._fetch_user_full_names(name),
            "attributes_by_scope": attributes_by_scope,
            # The server omits attributes an entity never set, so a
            # boolean column would have no value to paint for exactly the
            # rows where it is off. Seed every boolean attribute as False
            # and let the fetched values overwrite it.
            "boolean_attr_defaults": {
                scope: {
                    f"attr:{scope}:{attr_name}": False
                    for attr_name, definition in definitions.items()
                    if definition.get("type") == "boolean"
                }
                for scope, definitions in attributes_by_scope.items()
            },
        }

    def _apply_project_info(self, data: dict) -> None:
        """Use project info fetched by '_fetch_project_info_data'."""
        self._project_info = data["project_info"]
        self._appearance_defaults = data["appearance_defaults"]
        self._user_full_names = data["user_full_names"]
        self._attributes_by_scope = data["attributes_by_scope"]
        self._boolean_attr_defaults = data["boolean_attr_defaults"]
        self._version_attributes = self._attributes_by_scope["version"]
        self._rebuild_group_by_options()

    def _fetch_product_types(
        self, project_name: str
    ) -> list[dict[str, Any]]:
        """Return the product types in use in the project.

        ``get_project_entity`` serves the REST project payload, which
        does not carry ``productTypes`` - that field only exists on the
        GraphQL project. Without it the Product Type filter and the
        group-by-product-type axis have no values to offer.

        These entries carry names only; a product type's icon and color
        live on its base type, see :meth:`_product_appearance`.

        Args:
            project_name: Project to query.

        Returns:
            The project's ``productTypes`` entries, or an empty list
            when the query fails.
        """
        try:
            project = ayon_api.get_project(
                project_name, fields={"productTypes"}
            )
        except Exception:
            self.log.warning(
                "Failed to fetch product types for project '%s'",
                project_name,
                exc_info=True,
            )
            return []
        if not project:
            return []
        return project.get("productTypes") or []

    def _rebuild_group_by_options(self) -> None:
        """Recompute available group-by options from project metadata."""
        old_options = self._group_by_options.copy()
        options = list(BUILTIN_GROUPS)
        if self._version_attributes:
            options.extend(build_attribute_groups(
                self._version_attributes,
                menu_group="Version",
            ))
        product_attributes = self._attributes_by_scope.get("product")
        if product_attributes:
            options.extend(build_attribute_groups(
                product_attributes,
                scope="product",
                menu_group="Product",
            ))
        self._group_by_options = {option.key: option for option in options}
        if self._group_by_key not in self._group_by_options:
            self._group_by_key = GROUP_BY_NONE_KEY
        if old_options != self._group_by_options:
            self.group_by_options_changed.emit(self._group_by_options.copy())

    def _normalize_group_by_key(
        self,
        group_by: GroupByOption | str,
    ) -> str:
        """Normalize option/label input to a registered key.

        Args:
            group_by: A :class:`GroupByOption` instance, an option key,
                or an option label.

        Returns:
            Registered key string, or :data:`GROUP_BY_NONE_KEY` when the
            input cannot be matched.
        """
        if isinstance(group_by, GroupByOption):
            return (
                group_by.key
                if group_by.key in self._group_by_options
                else GROUP_BY_NONE_KEY
            )

        if group_by in self._group_by_options:
            return group_by

        for option in self._group_by_options.values():
            if option.label == group_by:
                return option.key

        return GROUP_BY_NONE_KEY

    def _product_appearance(
        self,
        product_type: str,
        product_base_type: str = "",
        default_icon: str = "category",
    ) -> tuple[str, str]:
        """Return the icon and color to paint for a product type.

        Product types carry no appearance of their own - the server
        keeps icons and colors on the project anatomy's product *base*
        types ("Product Types / Appearance overrides"), and anything
        without an override falls back to the anatomy's default
        appearance. So ``preview``, whose base type is ``render``, has
        to resolve through ``render`` to get its icon.

        Args:
            product_type: Product type name of the row.
            product_base_type: The row's base type, when known. Rows
                that do not carry one fall back to *product_type*,
                which resolves identically for every product type that
                names its own base type.
            default_icon: Icon to paint when the anatomy defines no
                default appearance either.

        Returns:
            Tuple of ``(icon name, color)``. The color is an empty
            string when nothing defines one.
        """
        name = product_base_type or product_type
        return (
            self._pinfo("productBaseTypes", name, "icon", default_icon),
            self._pinfo("productBaseTypes", name, "color", ""),
        )

    def _pinfo(
        self, category: str, name: str, key: str, default: Any = None
    ) -> Any:
        """Get a project info value by category and key.

        Categories that declare a fallback appearance in the project
        anatomy (product types) resolve to it before *default* is used, so
        an undefined product type still gets the anatomy's icon and colour
        instead of a generic placeholder.

        Args:
            category: One of ``"folderTypes"``, ``"taskTypes"``,
                ``"linkTypes"``, ``"statuses"``, ``"tags"``,
                ``"productTypes"`` or ``"productBaseTypes"``.
            name: The name of the entity to look up within the category.
            key: The name of the item to look up.
            default: The value to return if nothing else supplies one.

        Returns:
            The value for the given key in the given category, the
            category's anatomy fallback, or *default*.
        """
        value = (
            self._project_info.get("by_name", {})
            .get(category, {})
            .get(name, {})
            .get(key)
        )
        if value is None:
            value = self._appearance_defaults.get(category, {}).get(key)
        return default if value is None else value

    @staticmethod
    def _fetch_user_full_names(project_name: str) -> dict[str, str]:
        """Return a login to full-name mapping for the project's users.

        Author columns display the full name the way the web UI does; the
        login stays the stored value so filtering and sorting keep working
        against what the server indexes.

        Args:
            project_name: Project whose users should be resolved.

        Returns:
            Mapping of login name to full name. Users without a full name
            are omitted so callers can fall back to the login.
        """
        try:
            users = ayon_api.get_users(project_name=project_name) or []
        except Exception:  # noqa: BLE001 - users are a display nicety
            log.warning(
                "Could not fetch users for project %r", project_name,
                exc_info=True,
            )
            return {}
        output = {}
        for user in users:
            if not isinstance(user, dict):
                continue
            name = str(user.get("name") or "").strip()
            full_name = str(
                user["attrib"].get("fullName") or ""
            ).strip()
            if name and full_name:
                output[name] = full_name
        return output

    def _build_tag_chips(
        self, tags: list[str] | None
    ) -> list[tuple[str, str]]:
        """Return ``(name, colour)`` pairs for a row's tags.

        Colours come from the project anatomy tag definitions; tags that
        are not defined there fall back to an empty colour so the painter
        can use a neutral chip background.

        Args:
            tags: Tag names set on the entity, or ``None``.

        Returns:
            List of ``(tag_name, colour)`` tuples in their original order.
        """
        return [
            (tag, self._pinfo("tags", tag, "color", "") or "")
            for tag in (tags or [])
        ]

    @staticmethod
    def _version_filter_variables(
        version_filter: str = "",
        product_filter: str = "",
        task_filter: str = "",
        folder_filter: str = "",
        representation_filter: str = "",
        featured_only: list[str] | None = None,
        latest_per_folder: bool = False,
        search: str | None = None,
        has_reviewables: bool | None = None,
    ) -> dict[str, Any]:
        """Return the GraphQL variables of the version filters.

        Takes the keyword arguments of :meth:`_version_query_kwargs`.
        """
        return {
            "versionFilter": version_filter or "",
            "productFilter": product_filter or "",
            "taskFilter": task_filter or "",
            "folderFilter": folder_filter or "",
            "representationFilter": representation_filter or "",
            "featuredOnly": featured_only,
            "latestPerFolder": latest_per_folder,
            "search": search,
            "hasReviewables": has_reviewables,
        }

    def _get_versions_page(
        self,
        project_name: str,
        folder_id: str | None,
        page_size: int,
        cursor: str | None = None,
        sort_by: str | None = None,
        descending: bool = False,
        version_ids: list[str] | None = None,
        include_folder_children: bool = False,
        folder_ids: list[str] | None = None,
        product_ids: list[str] | None = None,
        version_filter: str = "",
        product_filter: str = "",
        task_filter: str = "",
        folder_filter: str = "",
        representation_filter: str = "",
        featured_only: list[str] | None = None,
        latest_per_folder: bool = False,
        search: str | None = None,
        has_reviewables: bool | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Fetch a single page of versions via GraphQL.

        Sort direction is expressed through the pagination parameters:
        ascending order uses ``first``/``after``, while descending order
        uses ``last``/``before``.  This maps directly onto the AYON
        backend's cursor-based pagination which applies ``DESC`` only
        when ``last`` is set.

        Args:
            project_name: AYON project name.
            folder_id: Filter by a single folder ID, or ``None``.
                Ignored when *folder_ids* is provided.
            page_size: Maximum number of edges to return.
            cursor: GraphQL cursor from the previous page, or ``None``
                for the first page.
            sort_by: Valid GraphQL ``sortBy`` value, or ``None`` to use
                the server default (``creation_order``).
            descending: When ``True`` use ``last``/``before`` pagination
                to obtain results in descending order.
            version_ids: Optional list of version IDs to restrict
                results to.
            include_folder_children: Whether to include versions from
                child folders.
            folder_ids: When provided, filters by this explicit list of
                folder IDs instead of the single *folder_id*.
            product_ids: When provided, filters versions to only those
                belonging to these product IDs.
            version_filter: JSON-encoded version filter string.
            product_filter: JSON-encoded product filter string.
            task_filter: JSON-encoded task filter string.
            folder_filter: JSON-encoded folder filter string.
            representation_filter: JSON-encoded representation filter
                string; keeps versions with a matching representation.
            featured_only: Featured version types to query.
            latest_per_folder: Whether to return one version per folder.
            search: Full-text versions search string.
            has_reviewables: Whether versions must have reviewables.

        Returns:
            Tuple of (edges list, pageInfo dict).

        Raises:
            RuntimeError: If there is no server connection or the
                query returns errors.
        """
        con = ayon_api.get_server_api_connection()
        if not con:
            raise RuntimeError("No server connection")

        if folder_ids is not None:
            resolved_folder_ids: list[str] | None = folder_ids
        elif folder_id is not None:
            resolved_folder_ids = [folder_id]
        else:
            resolved_folder_ids = None

        variables: dict[str, Any] = {
            "projectName": project_name,
            "sortBy": sort_by,
            "folderIds": resolved_folder_ids,
            "includeFolderChildren": include_folder_children,
            "versionIds": version_ids if version_ids is not None else None,
            "productIds": product_ids if product_ids else None,
            **self._version_filter_variables(
                version_filter=version_filter,
                product_filter=product_filter,
                task_filter=task_filter,
                folder_filter=folder_filter,
                representation_filter=representation_filter,
                featured_only=featured_only,
                latest_per_folder=latest_per_folder,
                search=search,
                has_reviewables=has_reviewables,
            ),
        }
        if descending:
            variables["last"] = page_size
            variables["before"] = cursor or None
        else:
            variables["first"] = page_size
            variables["after"] = cursor or None

        requested_keys = set(self._requested_column_keys or ())
        requested_keys.update(
            self._column_manager.get_required_query_keys(
                self._get_column_context()
            )
        )
        requested_keys.update(_INSPECTOR_COLUMN_KEYS)
        filter_field_keys = {
            "status": "status",
            "tags": "tags",
            "productType": "productType",
            "productBaseType": "productBaseType",
            "productStatus": "productStatus",
            "taskType": "taskType",
            "taskStatus": "taskStatus",
            "task": "task",
            "taskTags": "taskTags",
            "folderStatus": "folderStatus",
            "representationExtension": "representationExtension",
        }
        requested_keys.update(
            field_key
            for key, field_key in filter_field_keys.items()
            if any(item[0] == key for item in self._query_filter_criteria)
        )
        requested_keys.update(
            key
            for key, _, _, _ in self._query_filter_criteria
            if key.startswith("attr:")
        )
        resp = con.query_graphql(
            get_versions_query(requested_keys),
            variables,
        )

        if resp.errors:
            raise RuntimeError(resp.errors)
        payload = resp.data["data"]
        versions_block = payload["project"]["versions"]
        return versions_block["edges"], versions_block["pageInfo"]

    def _transform_version_edge(self, edge: dict[str, Any]) -> dict[str, Any]:
        """Transform a GraphQL version edge into a table row dict.

        Args:
            edge: A single GraphQL edge from the versions query.

        Returns:
            Flat dict suitable for
            :class:`~ayon_ui_qt.components.table_model.PaginatedTableModel`.
        """
        n = edge["node"]
        all_attrib = self._decode_attributes(n.get("allAttrib"))
        version_data = self._decode_attributes(n.get("data"))
        status = n.get("status", "")
        product = n.get("product", {})
        product_attrib = self._decode_attributes(product.get("allAttrib"))
        folder = product.get("folder", {}) or {}
        folder_attrib = self._decode_attributes(folder.get("allAttrib"))
        product_type = product.get("productType", "")
        product_base_type = product.get("productBaseType", "")
        product_icon, product_icon_color = self._product_appearance(
            product_type, product_base_type
        )
        folder_type = folder.get("folderType", "")
        task = n.get("task", {}) or {}
        task_attrib = self._decode_attributes(task.get("allAttrib"))
        frame_start = all_attrib.get("frameStart", "")
        frame_end = all_attrib.get("frameEnd", "")
        is_hero = n.get("name") == "HERO"
        version_name = n.get("name", "")
        if is_hero:
            version_number = abs(int(n.get("version", 0)))
            version_name = f"★ (v{version_number:03d})"
        row = {
            "project_name": self._current_project,
            "thumbnail": n.get("thumbnailId") or "",
            "thumbnailId": n.get("thumbnailId") or "",
            "product/version": (
                f"{product.get('name', '')} - {version_name}"
            ),
            "product/version__icon": (
                product_icon if product_type else "layers"
            ),
            "product/version__icon_color": product_icon_color,
            "status": status,
            "productStatus": product.get("status", ""),
            "folderStatus": folder.get("status", ""),
            "featuredVersionType": n.get("featuredVersionType", ""),
            "status__color": self._pinfo("statuses", status, "color"),
            "status__icon": self._pinfo("statuses", status, "icon"),
            "status__short": self._pinfo(
                "statuses", status, "shortName", ""
            ),
            "entityType": n.get("entityType", "Version"),
            "entityType__icon": "layers",
            "productType": product_type,
            "productBaseType": product_base_type or product_type,
            "productType__icon": product_icon,
            "productType__icon_color": product_icon_color,
            "productBaseType__icon": product_icon,
            "productBaseType__icon_color": product_icon_color,
            "folderName": folder.get("name", ""),
            "folderName__icon": self._pinfo(
                "folderTypes", folder_type, "icon", "folder"
            ),
            "folderName__icon_color": self._pinfo(
                "folderTypes", folder_type, "color"
            ),
            "author": n.get("author", ""),
            "author__label": self._user_full_names.get(
                n.get("author", ""), n.get("author", "")
            ),
            "version": version_name,
            "productName": product.get("name", ""),
            "taskType": task.get("taskType", ""),
            "taskStatus": task.get("status", ""),
            "task": task.get("name", ""),
            "task__icon": self._pinfo(
                "taskTypes", task.get("taskType", ""), "icon", "check_circle"
            ),
            "task__icon_color": self._pinfo(
                "taskTypes", task.get("taskType", ""), "color"
            ),
            "tags": ", ".join(n.get("tags", [])),
            "tags__chips": self._build_tag_chips(n.get("tags")),
            "taskTags": ", ".join(task.get("tags", [])),
            "taskTags__chips": self._build_tag_chips(task.get("tags")),
            # Raw timestamps: the Time column's delegate renders them as
            # a relative time on every paint, and the tooltip carries the
            # absolute local time.
            "createdAt": n.get("createdAt", ""),
            "createdAt__tooltip": _timestamp_to_date(n.get("createdAt", "")),
            "updatedAt": n.get("updatedAt", ""),
            "updatedAt__tooltip": _timestamp_to_date(n.get("updatedAt", "")),
            "fps": all_attrib.get("fps", ""),
            "width": folder_attrib.get("resolutionWidth", ""),
            "height": folder_attrib.get("resolutionHeight", ""),
            "pixelAspect": folder_attrib.get("pixelAspect", ""),
            "clipIn": folder_attrib.get("clipIn", ""),
            "clipOut": folder_attrib.get("clipOut", ""),
            "frameStart": frame_start,
            "frameEnd": frame_end,
            "handleStart": all_attrib.get("handleStart", ""),
            "handleEnd": all_attrib.get("handleEnd", ""),
            "step": (
                all_attrib["step"]
                if "step" in all_attrib
                else version_data.get("step", "")
            ),
            "machine": all_attrib.get("machine", ""),
            "source": all_attrib.get("source", ""),
            "path": n.get("path", ""),
            "comment": all_attrib.get("comment", ""),
            "id": n.get("id", ""),
            "productId": product.get("id", ""),
            "folderId": folder.get("id", ""),
            "taskId": task.get("id", ""),
            "heroVersionId": n.get("heroVersionId", ""),
        }
        for scope, attributes, has_entity in (
            ("version", all_attrib, True),
            ("product", product_attrib, bool(product)),
            ("task", task_attrib, bool(task)),
            ("folder", folder_attrib, bool(folder)),
        ):
            if has_entity:
                row.update(self._boolean_attr_defaults.get(scope, {}))
            for name, value in attributes.items():
                row[f"attr:{scope}:{name}"] = value
        return row
