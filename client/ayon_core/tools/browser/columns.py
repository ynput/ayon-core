"""Extension contract for deferred Browser columns."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable

from ayon_core.lib import Logger
from ayon_core.ui.components.table_filter import filter_values_match
from ayon_core.ui.components.table_model import FilterEntry, TableColumn

log = Logger.get_logger(__name__)


class BrowserColumnServices:
    """Narrow access to core-owned data useful to column providers."""

    def __init__(self, loader_controller: Any) -> None:
        self._loader_controller = loader_controller

    def get_versions_representation_count(
        self,
        project_name: str,
        version_ids: set[str],
    ) -> dict[str, int]:
        """Return representation counts for a batch of versions."""
        return self._loader_controller.get_versions_representation_count(
            project_name,
            version_ids,
        )


@dataclass(frozen=True)
class BrowserFilter:
    """Active Browser filter passed to a column provider."""

    key: str
    values: tuple[str, ...]
    use_substring: bool = False
    exclude: bool = False


@dataclass(frozen=True)
class BrowserColumnContext:
    """Immutable Browser state for column and row providers."""

    project_name: str | None
    category: str
    selected_folder_ids: tuple[str, ...]
    selected_task_ids: tuple[str, ...]
    enabled_column_keys: frozenset[str]
    active_filters: tuple[BrowserFilter, ...]
    group_by_key: str
    include_folder_children: bool

    @property
    def requested_keys(self) -> frozenset[str]:
        """Return keys needed by visible columns or active filters."""
        return self.enabled_column_keys | frozenset(
            item.key for item in self.active_filters
        )

    def filters_for(self, *keys: str) -> tuple[BrowserFilter, ...]:
        """Return active filters matching any of the passed keys."""
        requested = set(keys)
        return tuple(
            item for item in self.active_filters if item.key in requested
        )


class BrowserColumnProvider:
    """Base contract for addon-contributed Browser columns.

    Providers declare every key they own in ``column_keys`` and
    ``filter_keys``. ``enrich_rows`` runs in the Browser's existing
    page-fetch worker. The passed dictionaries already contain all data
    fetched by the core query, so providers should batch any additional
    lookups using the row IDs and must not interact with Qt widgets.
    Host or scene data is read in ``prepare``, which runs on the main
    thread.
    """

    identifier = ""
    column_keys: frozenset[str] = frozenset()
    filter_keys: frozenset[str] = frozenset()

    def get_columns(
        self,
        context: BrowserColumnContext,
    ) -> list[TableColumn]:
        """Return columns available in the current Browser context."""
        return []

    def get_filters(
        self,
        context: BrowserColumnContext,
    ) -> list[FilterEntry]:
        """Return filters handled by this provider."""
        return []

    def get_required_query_keys(
        self,
        context: BrowserColumnContext,
    ) -> set[str]:
        """Return core column keys that must be included in the base query."""
        return set()

    def prepare(self, context: BrowserColumnContext) -> None:
        """Read data that is only safe to read on the main thread.

        Called on the main thread before the Browser fetches or
        re-enriches rows, while the provider owns a visible column or an
        active filter. ``enrich_rows`` runs on a worker thread, so read
        host or scene state here and keep it for ``enrich_rows``.
        """

    def enrich_rows(
        self,
        context: BrowserColumnContext,
        rows: list[dict],
    ) -> None:
        """Add provider-owned values to already-fetched row dictionaries."""


class BrowserColumnManager:
    """Discover providers and coordinate deferred row enrichment."""

    def __init__(
        self,
        providers: Iterable[BrowserColumnProvider] = (),
    ) -> None:
        self._providers = self._validate_providers(providers)

    @staticmethod
    def _validate_providers(
        providers: list[BrowserColumnProvider],
    ) -> list[BrowserColumnProvider]:
        output = []
        identifiers = set()
        for provider in providers:
            identifier = str(provider.identifier).strip()
            if not identifier:
                log.warning("Ignoring Browser column provider without an ID")
                continue
            if identifier in identifiers:
                log.warning(
                    "Ignoring duplicate Browser column provider %r",
                    identifier,
                )
                continue
            identifiers.add(identifier)
            output.append(provider)
        return output

    def get_columns(
        self,
        context: BrowserColumnContext,
    ) -> list[TableColumn]:
        """Return contributed columns, rejecting duplicate keys."""
        if not context.project_name:
            return []
        output = []
        keys = set()
        for provider in self._providers:
            try:
                columns = provider.get_columns(context)
            except Exception:
                log.exception(
                    "Browser column provider %r failed to create columns",
                    provider.identifier,
                )
                continue
            for column in columns:
                if column.key not in provider.column_keys:
                    log.warning(
                        "Ignoring undeclared Browser column key %r from %r",
                        column.key,
                        provider.identifier,
                    )
                    continue
                if column.key in keys:
                    log.warning(
                        "Ignoring duplicate Browser column key %r",
                        column.key,
                    )
                    continue
                keys.add(column.key)
                output.append(column)
        return output

    def get_filters(
        self,
        context: BrowserColumnContext,
    ) -> list[FilterEntry]:
        """Return contributed filters, rejecting duplicate keys."""
        if not context.project_name:
            return []
        output = []
        keys = set()
        for provider in self._providers:
            try:
                filters = provider.get_filters(context)
            except Exception:
                log.exception(
                    "Browser column provider %r failed to create filters",
                    provider.identifier,
                )
                continue
            for item in filters:
                if item.key not in provider.filter_keys:
                    log.warning(
                        "Ignoring undeclared Browser filter key %r from %r",
                        item.key,
                        provider.identifier,
                    )
                    continue
                if item.key in keys:
                    log.warning(
                        "Ignoring duplicate Browser filter key %r",
                        item.key,
                    )
                    continue
                keys.add(item.key)
                output.append(item)
        return output

    def get_filter_keys(self, context: BrowserColumnContext) -> set[str]:
        """Return filter keys owned by contributed providers."""
        return {
            key
            for provider in self._providers
            for key in provider.filter_keys
        }

    def get_filtering_providers(
        self,
        context: BrowserColumnContext,
    ) -> list[BrowserColumnProvider]:
        """Return providers owning any of the active filters.

        Only compares keys, so it is cheap enough to call before
        deciding whether rows need provider data at all.
        """
        if not context.project_name:
            return []
        active_keys = {
            item.key for item in context.active_filters if item.values
        }
        if not active_keys:
            return []
        return [
            provider
            for provider in self._providers
            if not active_keys.isdisjoint(provider.filter_keys)
        ]

    def get_filter_query_keys(
        self,
        context: BrowserColumnContext,
    ) -> set[str]:
        """Return base-query fields the active provider filters need.

        Like :meth:`get_required_query_keys`, but only of the providers
        owning an active filter, as :meth:`filter_rows` runs only those.
        """
        filter_context = replace(context, enabled_column_keys=frozenset())
        output = set()
        for provider in self.get_filtering_providers(context):
            try:
                output.update(
                    provider.get_required_query_keys(filter_context)
                )
            except Exception:
                log.exception(
                    "Browser column provider %r failed to request fields",
                    provider.identifier,
                )
        return output

    def filter_rows(
        self,
        context: BrowserColumnContext,
        rows: list[dict],
    ) -> list[dict]:
        """Return the rows passing the active provider-owned filters.

        Runs ``enrich_rows`` only of the providers owning an active
        filter, visible columns are ignored. Rows are returned as they
        are when no provider filter is active.

        Like the table's filter, a filter the provider does not offer in
        the context is ignored.

        Args:
            context: Browser state with the active filters.
            rows: Row dictionaries, enriched in place.

        Returns:
            Rows matching all active provider-owned filters.
        """
        providers = self.get_filtering_providers(context)
        if not providers or not rows:
            return rows

        filter_context = replace(context, enabled_column_keys=frozenset())
        offered_keys: set[str] = set()
        for provider in providers:
            try:
                provider_keys = provider.filter_keys & {
                    item.key for item in provider.get_filters(context)
                }
                if not provider_keys:
                    continue
                offered_keys |= provider_keys
                provider.enrich_rows(filter_context, rows)
            except Exception:
                log.exception(
                    "Browser column provider %r failed to filter rows",
                    provider.identifier,
                )

        filters = [
            item
            for item in context.active_filters
            if item.values and item.key in offered_keys
        ]
        if not filters:
            return rows
        return [
            row
            for row in rows
            if all(
                filter_values_match(
                    row.get(item.key), item.values, item.use_substring
                ) != item.exclude
                for item in filters
            )
        ]

    def get_required_query_keys(
        self,
        context: BrowserColumnContext,
    ) -> set[str]:
        """Return base-query fields needed by active providers."""
        if not context.project_name:
            return set()
        output = set()
        for provider in self._providers:
            owned_keys = provider.column_keys | provider.filter_keys
            if context.requested_keys.isdisjoint(owned_keys):
                continue
            try:
                output.update(provider.get_required_query_keys(context))
            except Exception:
                log.exception(
                    "Browser column provider %r failed to request fields",
                    provider.identifier,
                )
        return output

    def prepare(self, context: BrowserColumnContext) -> None:
        """Run ``prepare`` of providers needed by columns or filters.

        Must be called on the main thread.
        """
        if not context.project_name:
            return
        for provider in self._providers:
            owned_keys = provider.column_keys | provider.filter_keys
            if context.requested_keys.isdisjoint(owned_keys):
                continue
            try:
                provider.prepare(context)
            except Exception:
                log.exception(
                    "Browser column provider %r failed to prepare",
                    provider.identifier,
                )

    def enrich_rows(
        self,
        context: BrowserColumnContext,
        rows: list[dict],
    ) -> list[dict]:
        """Run only providers needed by visible columns or active filters."""
        output = rows
        requested_keys = context.requested_keys
        if not output or not requested_keys or not context.project_name:
            return output

        for provider in self._providers:
            try:
                owned_keys = provider.column_keys | provider.filter_keys
                if requested_keys.isdisjoint(owned_keys):
                    continue
                provider.enrich_rows(context, output)
            except Exception:
                log.exception(
                    "Browser column provider %r failed to process rows",
                    provider.identifier,
                )
        return output
