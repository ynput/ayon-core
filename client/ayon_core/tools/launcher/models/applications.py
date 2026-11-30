from __future__ import annotations

import threading
from typing import Any, Iterable
from urllib.parse import urlparse

import ayon_api

from ayon_core.lib import Logger, NestedCacheItem, get_settings_variant


class ApplicationsModel:
    """Application items of applications addon shared by launcher models.

    Application items and validity of their executables are cached per
        project. Validity is reset when application items are fetched again.

    Args:
        controller (AbstractLauncherBackend): Launcher controller.

    """
    def __init__(self, controller):
        self._controller = controller
        self._log = Logger.get_logger(self.__class__.__name__)

        # Models are used from worker threads
        self._lock = threading.RLock()
        self._app_items = NestedCacheItem(levels=1, lifetime=300)
        self._executables_validity = {}
        self._studio_host_icons = None

        self._variant = get_settings_variant()

    def reset(self) -> None:
        with self._lock:
            self._app_items.reset()
            self._executables_validity = {}
            self._studio_host_icons = None

    def get_app_items(
        self, project_name: str | None
    ) -> list[dict[str, Any]]:
        """Get application items of a project from applications addon.

        Args:
            project_name (str | None): Project name.

        Returns:
            list[dict[str, Any]]: Application items. Empty if applications
                addon is missing, does not support application items or
                the request failed.

        """
        with self._lock:
            cache = self._app_items[project_name]
            if cache.is_valid:
                return cache.get_data()

            self._executables_validity[project_name] = {}
            app_items = []
            addon = self._get_applications_addon()
            if addon is not None and hasattr(addon, "get_application_items"):
                try:
                    app_items = addon.get_application_items(
                        project_name, variant=self._variant
                    )
                except Exception:
                    self._log.warning(
                        "Failed to get application items.", exc_info=True
                    )
            cache.update_data(app_items)
            return app_items

    def get_executables_validity(
        self, project_name: str, app_names: Iterable[str]
    ) -> dict[str, bool | None]:
        """Get validity of application executables on this machine.

        Only passed applications are validated, results are cached per
            project and reused for next calls.

        Nothing is validated if 'show_only_available' (the 'only_available'
            setting of applications addon) is disabled, or if executables
            can't be validated.

        Args:
            project_name (str): Project name.
            app_names (Iterable[str]): Full names of applications.

        Returns:
            dict[str, bool | None]: Validity by full application name.
                'None' means unknown validity. Applications without known
                validity may be missing.

        """
        app_names = set(app_names)
        if not app_names:
            return {}

        with self._lock:
            app_items = self.get_app_items(project_name)
            if not app_items:
                return {}

            # Value is the same for all items
            if app_items[0].get("show_only_available", True) is False:
                return {}

            addon = self._get_applications_addon()
            # Older versions of applications addon don't support validation
            if not hasattr(addon, "validate_app_items_executable_paths"):
                return {}

            validity = self._executables_validity[project_name]
            app_items_to_validate = [
                app_item
                for app_item in app_items
                if (
                    app_item["full_name"] in app_names
                    and app_item["full_name"] not in validity
                )
            ]
            if app_items_to_validate:
                try:
                    validity.update(
                        addon.validate_app_items_executable_paths(
                            app_items_to_validate
                        )
                    )
                except Exception:
                    self._log.warning(
                        "Failed to validate application executables.",
                        exc_info=True,
                    )

            return {
                app_name: validity[app_name]
                for app_name in app_names
                if app_name in validity
            }

    def get_host_icons(self, project_name: str | None) -> dict[str, str]:
        """Get icon urls of application hosts.

        Icons are taken from application items of the project. Studio
            settings of applications addon are used with older versions of
            the addon, which don't support application items.

        Args:
            project_name (str | None): Project name.

        Returns:
            dict[str, str]: Icon url by host name.

        """
        addon = self._get_applications_addon()
        if addon is None:
            return {}

        if not hasattr(addon, "get_application_items"):
            return self._get_studio_host_icons(addon)

        base_url = ayon_api.get_base_url()
        output = {}
        for app_item in self.get_app_items(project_name):
            host_name = app_item.get("host_name")
            icon = app_item.get("icon")
            if not host_name or not icon or host_name in output:
                continue
            url = icon.get("url")
            if not url:
                continue
            if icon.get("type") == "ayon_url" and not urlparse(url).scheme:
                url = f"{base_url}/{url}"
            output[host_name] = url
        return output

    def _get_studio_host_icons(self, addon) -> dict[str, str]:
        with self._lock:
            if self._studio_host_icons is not None:
                return self._studio_host_icons

            output = {}
            try:
                apps_manager = addon.get_applications_manager()
                for app_group in apps_manager.app_groups.values():
                    host_name = app_group.host_name
                    icon_filename = app_group.icon
                    if not host_name or not icon_filename:
                        continue
                    output[host_name] = addon.get_app_icon_url(
                        icon_filename, server=True
                    )
            except Exception:
                self._log.warning(
                    "Failed to get host icons", exc_info=True
                )
            self._studio_host_icons = output
            return output

    def _get_applications_addon(self):
        addons_manager = self._controller.get_addons_manager()
        return addons_manager.get("applications")
