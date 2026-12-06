"""User preferences of views in tools, e.g. visibility of thumbnails."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ayon_core.lib import (
    Logger,
    UserPreferences,
    UserPreferencesNotSupported,
)


class ViewPreferencesModel:
    """Preferences of views of a tool, stored on the server for the user.

    Each view is an item of the preference of the tool, e.g. item
    'folders' of 'io.ynput.core.launcher', so the preferences follow the
    user to other machines.

    The preference is received with a single request on first use and is
    cached. Changes are sent in a background thread, in the order they were
    made, so the UI does not wait for the server.

    Servers without the preferences API, older than AYON server 1.17.3,
    don't store the changes.

    Args:
        name: Namespaced name of the preference, e.g.
            'io.ynput.core.launcher'.

    """
    def __init__(self, name: str) -> None:
        self._preferences = UserPreferences(name)
        # A single worker sends the changes in order
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ViewPreferences"
        )
        self._log = Logger.get_logger(self.__class__.__name__)

    def get_view_preferences(self, view_name: str) -> dict[str, Any]:
        """Preferences of a view, empty if the user did not change any.

        The preference is received on first call, which blocks, call it
        in a background thread.

        Args:
            view_name: Name of the view, e.g. 'folders'.

        Returns:
            dict[str, Any]: Values by name, e.g. '{"thumbnails": False}'.

        """
        try:
            values = self._preferences.get_item(view_name, default={})
        except UserPreferencesNotSupported:
            return {}
        if not isinstance(values, dict):
            return {}
        return values

    def set_view_preference(
        self, view_name: str, key: str, value: Any
    ) -> None:
        """Store a preference of a view, without waiting for the server.

        Args:
            view_name: Name of the view, e.g. 'folders'.
            key: Name of the value, e.g. 'thumbnails'.
            value: JSON serializable value.

        """
        self._executor.submit(self._store, view_name, key, value)

    def _store(self, view_name: str, key: str, value: Any) -> None:
        try:
            values = self.get_view_preferences(view_name)
            values[key] = value
            self._preferences.set_item(view_name, values)
        except UserPreferencesNotSupported:
            pass
        except Exception:
            self._log.warning(
                "Failed to store preference '%s' of view '%s'.",
                key,
                view_name,
                exc_info=True,
            )
