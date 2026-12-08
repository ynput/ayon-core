"""Interface of controller used by workfile template build UI."""
from __future__ import annotations

import typing
from abc import ABC, abstractmethod
from typing import Any, Optional

if typing.TYPE_CHECKING:
    from ayon_core.lib import AbstractAttrDef


class AbstractTemplateBuildController(ABC):
    """Controller of placeholder dialog and template opening.

    The UI does not access the template builder directly, so the builder
        can live in a different process than the UI, e.g. in a host
        connected via IPC.
    """
    @abstractmethod
    def get_host_name(self) -> Optional[str]:
        """Name of host using the builder."""
        pass

    @abstractmethod
    def is_builder_available(self) -> bool:
        """Host has implemented logic of the template builder."""
        pass

    @abstractmethod
    def is_update_mode(self) -> bool:
        """Placeholder dialog updates a placeholder instead of creating."""
        pass

    @abstractmethod
    def get_update_item_info(self) -> Optional[dict[str, Any]]:
        """Information about the placeholder to update.

        Returns:
            Optional[dict[str, Any]]: Identifier of placeholder plugin
                under 'plugin_identifier' and placeholder data under
                'data'. None if there is nothing to update.

        """
        pass

    @abstractmethod
    def get_placeholder_plugin_items(self) -> list[dict[str, str]]:
        """Placeholder plugins that can create placeholders.

        Returns:
            list[dict[str, str]]: Items with 'identifier' and 'label'.

        """
        pass

    @abstractmethod
    def get_placeholder_options(
        self,
        plugin_identifier: str,
        options: Optional[dict[str, Any]] = None,
    ) -> list[AbstractAttrDef]:
        """Attribute definitions of placeholder plugin.

        Args:
            plugin_identifier (str): Placeholder plugin identifier.
            options (Optional[dict[str, Any]]): Current values.

        Returns:
            list[AbstractAttrDef]: Attribute definitions.

        """
        pass

    @abstractmethod
    def create_placeholder(
        self, plugin_identifier: str, options: dict[str, Any]
    ) -> None:
        """Create placeholder in the scene.

        Args:
            plugin_identifier (str): Placeholder plugin identifier.
            options (dict[str, Any]): Values of attribute definitions.

        """
        pass

    @abstractmethod
    def update_placeholder(self, options: dict[str, Any]) -> None:
        """Update the placeholder of update mode.

        Args:
            options (dict[str, Any]): Values of attribute definitions.

        """
        pass

    @abstractmethod
    def open_template(self) -> None:
        """Open template of the current context in the host."""
        pass
