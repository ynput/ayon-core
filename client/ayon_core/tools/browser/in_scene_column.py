"""Loaded-in-scene column implemented through the Browser extension contract.

Everything the "In Scene" feature needs - the host lookup, container
querying, representation-to-version resolution and caching - lives here
rather than being spread across the Browser controller. The controller
only knows this provider exists; it does not know what a "container" is
or that "load.finished" is relevant to it - this provider subscribes to
that event itself, the same way any other Browser event listener would.

Only meaningful inside a DCC host: a standalone Browser session has no
scene to check versions against, so the column and filter are both
withheld until a host is registered.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

import ayon_api

from ayon_core.host import AbstractHost, ILoadHost
from ayon_core.lib import CacheItem, Logger
from ayon_core.pipeline import registered_host
from ayon_core.ui.components.table_model import FilterEntry, TableColumn

from .columns import (
    BrowserColumnContext,
    BrowserColumnProvider,
)
from .server_capabilities import server_supports_representation_filter

log = Logger.get_logger(__name__)

IN_SCENE_KEY = "inScene"

_LOADED_COLOR = "#50aa50"
_NOT_LOADED_COLOR = "#5a5a5a"


# Minimal GraphQL query to get version id + product id from representation
# in a single query
_VERSIONS_BY_REPRESENTATIONS_QUERY = """
query GetVersionsByRepresentations(
  $projectName: String!,
  $representationFilter: String,
) {
  project(name: $projectName) {
    versions(representationFilter: $representationFilter) {
      edges {
        node {
          id
          productId
        }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class _LoadedIds:
    """Version and product ids resolved from the scene's containers.

    Product ids let a product-grouped row answer "is any version of this
    product loaded", not just its one featured version.
    """

    version_ids: frozenset[str] = frozenset()
    product_ids: frozenset[str] = frozenset()


class InSceneColumnProvider(BrowserColumnProvider):
    """Flags versions represented by containers in the current scene."""

    identifier = "in_scene"
    column_keys = frozenset({IN_SCENE_KEY})
    filter_keys = frozenset({IN_SCENE_KEY})

    #: How long the scene's containers read in `prepare` stay valid. Kept
    #: short (rather than unset) so a container loaded/removed through
    #: some other tool still shows up without waiting on the
    #: "load.finished" event this provider listens for below.
    lifetime = 15  # seconds

    def __init__(
        self,
        host: AbstractHost | None = None,
        loader_controller: Any | None = None,
    ) -> None:
        # `None` defers to `registered_host()` on every lookup, so a host
        # registered after this provider is constructed is still picked
        # up - the same pattern `SceneInventoryController` uses.
        self._host = host
        # '(representation id, project name)' of the scene's containers,
        #   read on the main thread by 'prepare'.
        self._scene_repre_ids_cache = CacheItem(
            default_factory=frozenset, lifetime=self.lifetime
        )
        # '(project name, representation ids, loaded ids)' last resolved
        #   on the server, replaced as a whole so worker threads never see
        #   a partial update.
        self._resolved: tuple[str | None, frozenset[str], _LoadedIds] = (
            None, frozenset(), _LoadedIds()
        )
        # Subscribing directly to Browser's own event bus - rather than
        # the controller pushing an "invalidate everything" call into
        # every provider - keeps this provider the only place that knows
        # a fresh Load means its cached scene state is stale.
        if loader_controller is not None:
            loader_controller.register_event_callback(
                "load.finished", self._on_load_finished
            )

    def get_columns(
        self,
        context: BrowserColumnContext,
    ) -> list[TableColumn]:
        if not self._is_enabled():
            return []
        return [
            TableColumn(
                IN_SCENE_KEY, "In scene",
                width=80,
                sortable=False,
                icon="how_to_reg",
                entity="Version",
            ),
        ]

    def get_filters(
        self,
        context: BrowserColumnContext,
    ) -> list[FilterEntry]:
        if not self._is_enabled():
            return []
        return [
            FilterEntry(
                IN_SCENE_KEY, "In scene",
                options=["Yes", "No"],
                icon="how_to_reg", entity="Version", single_select=True,
            ),
        ]

    def prepare(self, context: BrowserColumnContext) -> None:
        # Reading the scene off the main thread crashes Maya and breaks
        #   Nuke script loading, so 'enrich_rows' only uses this snapshot.
        host = self._get_host()
        if host is None or self._scene_repre_ids_cache.is_valid:
            return
        self._scene_repre_ids_cache.update_data(
            self._read_scene_repre_ids(host)
        )

    def enrich_rows(
        self,
        context: BrowserColumnContext,
        rows: list[dict],
    ) -> None:
        # `BrowserColumnManager` already only calls this when the column
        # is visible or the filter is active, so the loaded-ids lookup
        # (a server round trip when the scene's containers changed) is
        # skipped whenever nobody is looking at this data.
        if self._get_host() is None:
            return
        loaded = self._get_loaded_ids(context.project_name)
        supported_entity_types = {"Product", "Version"}
        for row in rows:
            if row.get("entityType") not in supported_entity_types:
                continue
            if "has_children" in row:
                # A group-header row. Only the product axis carries
                # stable product ids to check "any version loaded"
                # against - other axes (status, tags, task type, ...)
                # group rows across many products, so there is no
                # single true answer. Leave the cell blank rather than
                # claim "No".
                product_ids = row.get("_product_ids")
                if not product_ids:
                    continue
                in_scene = not loaded.product_ids.isdisjoint(product_ids)
            else:
                in_scene = row.get("id") in loaded.version_ids

            row[IN_SCENE_KEY] = "Yes" if in_scene else "No"
            row[f"{IN_SCENE_KEY}__color"] = (
                _LOADED_COLOR if in_scene else _NOT_LOADED_COLOR
            )

    def _on_load_finished(self, event: dict) -> None:
        """Mark the scene's containers as needing a recheck."""
        if not event.get("error_info"):
            self._scene_repre_ids_cache.set_invalid()

    def _is_enabled(self) -> bool:
        return self._get_host() is not None

    def _get_host(self) -> AbstractHost | None:
        if self._host is not None:
            return self._host
        return registered_host()

    def _read_scene_repre_ids(
        self,
        host: AbstractHost,
    ) -> frozenset[tuple[str, str | None]]:
        """Return representation ids and projects of the scene's containers.

        Must be called on the main thread.
        """
        try:
            if isinstance(host, ILoadHost):
                containers = host.get_containers()
            else:
                containers = host.ls()
            # Hosts may return a generator that reads the scene while
            #   iterated, so it is iterated inside the 'try' too.
            return frozenset(
                (container["representation"], container.get("project_name"))
                for container in containers
                if self._is_uuid(container.get("representation"))
            )
        except Exception:
            log.error("Failed to collect loaded versions.", exc_info=True)
            return frozenset()

    def _get_loaded_ids(self, project_name: str | None) -> _LoadedIds:
        """Return version and product ids represented by loaded containers.

        Uses the containers read by `prepare`, never the scene itself, as
        this runs on a worker thread.

        Args:
            project_name: The project name the browser is viewing. Not
              necessarily the current context's project.
        """
        if not project_name:
            return _LoadedIds()

        # Skip representations from a project other than the one Browser
        #   is viewing
        repre_ids = frozenset(
            repre_id
            for repre_id, repre_project in (
                self._scene_repre_ids_cache.get_data()
            )
            if not repre_project or repre_project == project_name
        )
        resolved_project, resolved_repre_ids, loaded = self._resolved
        if (
            resolved_project == project_name
            and resolved_repre_ids == repre_ids
        ):
            return loaded

        # Query version and product ids from server
        loaded = None
        if repre_ids:
            # TODO: Backwards compatibility for AYON server < 1.16.7.
            #   Remove this once 1.16.7 is the minimum supported server.
            #   Always resolve via the representation filter.
            if server_supports_representation_filter():
                loaded = self._resolve_via_representation_filter(
                    project_name, repre_ids
                )
            else:
                loaded = self._resolve_via_representations_then_versions(
                    project_name, repre_ids
                )
        loaded = loaded or _LoadedIds()
        self._resolved = (project_name, repre_ids, loaded)
        return loaded

    @staticmethod
    def _is_uuid(value: Any) -> bool:
        try:
            uuid.UUID(value)
        except (ValueError, TypeError, AttributeError):
            return False
        return True

    @staticmethod
    def _resolve_via_representation_filter(
        project_name: str,
        repre_ids: set[str],
    ) -> _LoadedIds | None:
        """Resolve loaded ids in a single round trip, where supported.

        The versions resolver's ``representationFilter`` argument keeps
        versions that have a matching representation, so this needs no
        separate representation -> version lookup at all. Only exists
        on newer servers (see `server_supports_representation_filter`),
        and ``None`` here means "not attempted" - the caller falls back
        to the older two-step resolution.
        """
        con = ayon_api.get_server_api_connection()
        if not con:
            return None
        response = con.query_graphql(
            _VERSIONS_BY_REPRESENTATIONS_QUERY,
            {
                "projectName": project_name,
                "representationFilter": json.dumps({
                    "conditions": [{
                        "key": "id",
                        "value": list(repre_ids),
                        "operator": "in",
                    }],
                }),
            },
        )
        if response.errors:
            log.error(
                "representationFilter versions query failed: %s",
                response.errors,
            )
            return None
        edges = (
            response.data["data"]["project"]["versions"]["edges"]
        )
        return _LoadedIds(
            version_ids=frozenset(edge["node"]["id"] for edge in edges),
            product_ids=frozenset(
                edge["node"]["productId"]
                for edge in edges
                if edge["node"].get("productId")
            ),
        )

    @staticmethod
    def _resolve_via_representations_then_versions(
        project_name: str,
        repre_ids: set[str],
    ) -> _LoadedIds:
        """Resolve loaded ids the old way: representations, then versions.

        Two round trips instead of one, for servers whose versions
        resolver does not accept ``representationFilter``.
        """
        representations = ayon_api.get_representations(
            project_name,
            repre_ids,
            fields=["versionId"],
        )
        version_ids = {
            representation["versionId"]
            for representation in representations
            if representation.get("versionId")
        }

        product_ids: set[str] = set()
        if version_ids:
            versions = ayon_api.get_versions(
                project_name,
                version_ids=version_ids,
                fields=["productId"],
            )
            product_ids = {
                version["productId"]
                for version in versions
                if version.get("productId")
            }

        return _LoadedIds(
            version_ids=frozenset(version_ids),
            product_ids=frozenset(product_ids),
        )
