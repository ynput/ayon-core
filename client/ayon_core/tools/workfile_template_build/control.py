"""Controller using workfile template builder of the current process."""
from __future__ import annotations

import os
import typing
from typing import Any, Optional

from .abstract import AbstractTemplateBuildController

if typing.TYPE_CHECKING:
    from ayon_core.lib import AbstractAttrDef
    from ayon_core.pipeline.workfile.workfile_template_builder import (
        AbstractTemplateBuilder,
        PlaceholderItem,
        PlaceholderPlugin,
    )


class TemplateBuildController(AbstractTemplateBuildController):
    """Controller using template builder in the current process.

    Args:
        host (Any): Host integration.
        builder (Optional[AbstractTemplateBuilder]): Template builder of
            the host. None if the host does not implement the builder.

    """
    def __init__(
        self,
        host: Any,
        builder: Optional[AbstractTemplateBuilder],
    ) -> None:
        self._host = host
        self._builder = builder
        self._update_mode = False
        self._update_item: Optional[PlaceholderItem] = None

    def set_create_mode(self) -> None:
        """Placeholder dialog creates new placeholders."""
        self._update_mode = False
        self._update_item = None

    def set_update_mode(
        self, update_item: Optional[PlaceholderItem]
    ) -> None:
        """Placeholder dialog updates the placeholder.

        Args:
            update_item (Optional[PlaceholderItem]): Placeholder to update.
                The dialog shows a message if is None.

        """
        self._update_mode = True
        self._update_item = update_item

    def get_host_name(self) -> Optional[str]:
        host_name = getattr(self._host, "name", None)
        if not host_name:
            host_name = os.getenv("AYON_HOST_NAME")
        return host_name

    def is_builder_available(self) -> bool:
        return bool(self._builder)

    def is_update_mode(self) -> bool:
        return self._update_mode

    def get_update_item_info(self) -> Optional[dict[str, Any]]:
        if self._update_item is None:
            return None
        return {
            "plugin_identifier": self._update_item.plugin.identifier,
            "data": self._update_item.to_dict(),
        }

    def get_placeholder_plugin_items(self) -> list[dict[str, str]]:
        if not self._builder:
            return []
        return [
            {"identifier": identifier, "label": plugin.label or identifier}
            for identifier, plugin in (
                self._builder.placeholder_plugins.items()
            )
        ]

    def get_placeholder_options(
        self,
        plugin_identifier: str,
        options: Optional[dict[str, Any]] = None,
    ) -> list[AbstractAttrDef]:
        plugin = self._get_plugin(plugin_identifier)
        return plugin.get_placeholder_options(options)

    def create_placeholder(
        self, plugin_identifier: str, options: dict[str, Any]
    ) -> None:
        plugin = self._get_plugin(plugin_identifier)
        plugin.create_placeholder(options)

    def update_placeholder(self, options: dict[str, Any]) -> None:
        if self._update_item is None:
            raise ValueError("There is no placeholder to update.")
        plugin = self._update_item.plugin
        plugin.update_placeholder(self._update_item, options)

    def open_template(self) -> None:
        if not self._builder:
            raise ValueError(
                f"Host '{self.get_host_name()}' does not have implemented"
                " logic for template workfile build."
            )
        self._builder.open_template()

    def _get_plugin(self, plugin_identifier: str) -> PlaceholderPlugin:
        if not self._builder:
            raise ValueError("Template builder is not available.")
        plugin = self._builder.placeholder_plugins.get(plugin_identifier)
        if plugin is None:
            raise ValueError(
                f"Placeholder plugin '{plugin_identifier}' was not found."
            )
        return plugin
