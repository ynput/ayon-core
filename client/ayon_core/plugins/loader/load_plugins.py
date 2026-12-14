"""Load representations with load plugins from the loader tool."""
from __future__ import annotations

import collections
from typing import Any, Optional

from ayon_core.pipeline.actions import (
    ActionForm,
    LoaderActionAlternativeItem,
    LoaderActionItem,
    LoaderActionPlugin,
    LoaderActionResult,
    LoaderActionSelection,
    LoaderActionTriggerInfo,
)
from ayon_core.pipeline.load import (
    LoadContext,
    LoadItem,
    LoadPlugin,
    RepresentationContext,
)
from ayon_core.pipeline.load.plugins import LegacyLoadPlugin

OPTIONS_LAUNCH_ID = "options"


class LoadPluginsAction(LoaderActionPlugin):
    """Show load plugins as loader actions.

    Shows an action per load plugin and representation name, for the
        selected representations it can load. The whole selection is loaded
        in one call, so plugins can handle it at once.

    Legacy 'LoaderPlugin' classes are listed by the loader tool itself.
    """
    identifier = "core.load-plugins"

    def __init__(self, context) -> None:
        super().__init__(context)
        self._load_context: LoadContext | None = None

    def get_action_items(
        self, selection: LoaderActionSelection
    ) -> list[LoaderActionItem]:
        plugins = self._get_plugins()
        if not plugins:
            return []

        contexts_by_name = collections.defaultdict(list)
        for context in _get_selection_contexts(
            selection, selection.selected_ids, selection.selected_type
        ):
            contexts_by_name[context.representation_name].append(context)

        items = []
        for plugin in plugins:
            label = plugin.label or plugin.identifier
            for repre_name, contexts in contexts_by_name.items():
                contexts = [
                    context
                    for context in contexts
                    if plugin.is_representation_compatible(context)
                ]
                if not contexts:
                    continue
                alternative_launch_items = []
                if plugin.get_options(contexts):
                    alternative_launch_items.append(
                        LoaderActionAlternativeItem(
                            OPTIONS_LAUNCH_ID, tooltip="Load with options"
                        )
                    )
                items.append(LoaderActionItem(
                    label=f"{label} ({repre_name})",
                    order=plugin.order,
                    icon=plugin.icon,
                    data={
                        "plugin": plugin.identifier,
                        "representation_ids": [
                            context.representation_id for context in contexts
                        ],
                    },
                    alternative_launch_items=alternative_launch_items,
                ))
        return items

    def execute_action(
        self,
        selection: LoaderActionSelection,
        data: dict[str, Any],
        form_values: dict[str, Any],
        trigger_info: LoaderActionTriggerInfo,
    ) -> Optional[LoaderActionResult]:
        load_context = self._get_load_context()
        plugin = load_context.get_plugin(data["plugin"])
        if plugin is None:
            return LoaderActionResult(
                f"Load plugin '{data['plugin']}' was not found",
                success=False,
            )

        contexts = _get_selection_contexts(
            selection, data["representation_ids"], "representation"
        )
        attr_defs = plugin.get_options(contexts)
        if (
            attr_defs
            and not form_values
            and trigger_info.alternative_identifier == OPTIONS_LAUNCH_ID
        ):
            return LoaderActionResult(form=ActionForm(
                title=f"{plugin.label or plugin.identifier} options",
                fields=attr_defs,
                submit_label="Load",
            ))

        options = {
            attr_def.key: attr_def.default
            for attr_def in attr_defs
            if attr_def.key
        }
        options.update(form_values or {})
        result = load_context.load_representations(
            plugin.identifier,
            [LoadItem(context, options=dict(options)) for context in contexts],
        )
        if result.success:
            return LoaderActionResult(f"Loaded {len(contexts)} item(s)")

        errors = "\n".join(
            f"{item.item.context.product_name}: {item.error}"
            for item in result.errors
        )
        return LoaderActionResult(
            f"Failed to load {len(result.errors)} of {len(contexts)}"
            f" item(s)\n{errors}",
            success=False,
        )

    def _get_load_context(self) -> LoadContext | None:
        if self._load_context is None:
            host = self._context.get_host()
            if host is None:
                return None
            self._load_context = LoadContext(host)
        return self._load_context

    def _get_plugins(self) -> list[LoadPlugin]:
        load_context = self._get_load_context()
        if load_context is None:
            return []
        return [
            plugin
            for plugin in load_context.get_plugins().values()
            if plugin.enabled and not isinstance(plugin, LegacyLoadPlugin)
        ]


def _get_selection_contexts(
    selection: LoaderActionSelection,
    selected_ids: set[str] | list[str],
    selected_type: str,
) -> list[RepresentationContext]:
    """Representation contexts of selected versions or representations."""
    entities = selection.entities
    if selected_type == "representation":
        repres = entities.get_representations(set(selected_ids))
    elif selected_type == "version":
        repres = entities.get_versions_representations(set(selected_ids))
    else:
        return []
    if not repres:
        return []

    versions_by_id = {
        version["id"]: version
        for version in entities.get_versions(
            {repre["versionId"] for repre in repres}
        )
    }
    products_by_id = {
        product["id"]: product
        for product in entities.get_products(
            {version["productId"] for version in versions_by_id.values()}
        )
    }
    folders_by_id = {
        folder["id"]: folder
        for folder in entities.get_folders(
            {product["folderId"] for product in products_by_id.values()}
        )
    }
    project_entity = entities.get_project()
    contexts = []
    for repre in repres:
        version = versions_by_id.get(repre["versionId"])
        if version is None:
            continue
        product = products_by_id[version["productId"]]
        contexts.append(RepresentationContext(
            project_entity=project_entity,
            folder_entity=folders_by_id[product["folderId"]],
            product_entity=product,
            version_entity=version,
            representation_entity=repre,
        ))
    return contexts
