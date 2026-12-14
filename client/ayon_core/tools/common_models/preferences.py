"""Preferences of the user stored on the server, used by tools."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ayon_core.lib import (
    Logger,
    UserPreferences,
    UserPreferencesNotSupported,
)


class PreferencesModel:
    """Preferences of the user, stored on the server.

    They follow the user to other machines. Each preference is received
    with a single request on first use and cached. Changes are sent in a
    background thread, in the order they were made, so the UI does not
    wait for the server.

    Servers without the preferences API, older than AYON server 1.17.3,
    don't store the changes.

    """
    def __init__(self) -> None:
        self._preferences_by_name: dict[str, UserPreferences] = {}
        self._lock = threading.Lock()
        # A single worker sends the changes in order
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="Preferences"
        )
        self._log = Logger.get_logger(self.__class__.__name__)

    def get_item(self, name: str, key: str) -> Any:
        """Item of a preference, 'None' if the user did not store it.

        The preference is received on first call, which blocks, call it
        in a background thread.

        Args:
            name: Namespaced name of the preference, e.g.
                'io.ynput.core.launcher'.
            key: Key of the item, e.g. 'folders'.

        """
        try:
            return self._get_preferences(name).get_item(key, None)
        except UserPreferencesNotSupported:
            return None

    def set_item(self, name: str, key: str, value: Any) -> None:
        """Store an item of a preference, without waiting for the server.

        Args:
            name: Namespaced name of the preference, e.g.
                'io.ynput.core.launcher'.
            key: Key of the item, e.g. 'folders'.
            value: JSON serializable value.

        """
        self._executor.submit(self._set_item, name, key, value)

    def _get_preferences(self, name: str) -> UserPreferences:
        with self._lock:
            preferences = self._preferences_by_name.get(name)
            if preferences is None:
                preferences = UserPreferences(name)
                self._preferences_by_name[name] = preferences
            return preferences

    def _set_item(self, name: str, key: str, value: Any) -> None:
        try:
            self._get_preferences(name).set_item(key, value)
        except UserPreferencesNotSupported:
            pass
        except Exception:
            self._log.warning(
                "Failed to store '%s' of preference '%s'.",
                key,
                name,
                exc_info=True,
            )
