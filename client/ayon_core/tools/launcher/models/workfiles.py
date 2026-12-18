from __future__ import annotations

import os
from typing import Optional

import arrow
import ayon_api

from ayon_core.lib import (
    Logger,
    NestedCacheItem,
)
from ayon_core.pipeline import Anatomy
from ayon_core.pipeline.workfile.task_usage import (
    TaskUsageItem,
    get_tasks_usage_items,
    is_task_usage_enabled_in_project,
)
from ayon_core.tools.launcher.abstract import (
    WorkfileItem,
    AbstractLauncherBackend,
)


def _ignore_auto_generated_description(description: str) -> str:
    """Clear auto-generated comments from the description.

    TODO: This is a temporary hack.
      Filter these with an explicit or customizable state instead
      see https://github.com/ynput/ayon-core/pull/2282#discussion_r4424589237

    Args:
        description: The description to clear.

    Returns:
        The description with the auto-generated comments cleared.

    """
    if description.startswith("Incremented by publishing"):
        return ""
    return description


class WorkfilesModel:
    def __init__(self, controller: AbstractLauncherBackend):
        self._controller = controller

        self._log = Logger.get_logger(self.__class__.__name__)

        self._workfile_items = NestedCacheItem(
            levels=2, default_factory=list, lifetime=60,
        )

    def reset(self) -> None:
        self._workfile_items.reset()

    def get_tasks_in_use_sessions(
        self,
        project_name: str,
        task_ids: list[str],
    ) -> dict[str, list[TaskUsageItem]]:
        """Sessions of running applications working on tasks.

        Args:
            project_name (str): Project name.
            task_ids (list[str]): Task ids.

        Returns:
            dict[str, list[TaskUsageItem]]: Sessions by task id. Empty if
                task in-use tracking is not used in the project.

        """
        try:
            if not is_task_usage_enabled_in_project(
                project_name,
                project_settings=self._controller.get_project_settings(
                    project_name
                ),
            ):
                return {}
            return get_tasks_usage_items(project_name, task_ids)
        except Exception:
            self._log.debug(
                "Failed to receive task in-use sessions.", exc_info=True
            )
        return {}

    def get_workfile_items(
        self,
        project_name: Optional[str],
        task_id: Optional[str],
    ) -> list[WorkfileItem]:
        if not project_name or not task_id:
            return []

        cache = self._workfile_items[project_name][task_id]
        if cache.is_valid:
            return cache.get_data()

        project_entity = self._controller.get_project_entity(project_name)
        host_icons = self._get_host_icons(project_name)
        anatomy = Anatomy(project_name, project_entity=project_entity)
        items = []
        for workfile_entity in ayon_api.get_workfiles_info(
            project_name,
            task_ids={task_id},
            fields={
                "id", "path", "data", "updatedAt", "updatedBy", "attrib",
            },
        ):
            rootless_path = workfile_entity["path"]
            exists = False
            path = None
            try:
                path = anatomy.fill_root(rootless_path)
                exists = os.path.exists(path)
            except Exception:
                self._log.warning(
                    "Failed to fill root for workfile path",
                    exc_info=True,
                )

            mod_time = None
            file_size = None
            if path and exists:
                mod_time = os.path.getmtime(path)
                file_size = os.path.getsize(path)
            else:
                updated_at = workfile_entity["updatedAt"]
                if updated_at:
                    mod_time = float(
                        arrow.get(updated_at).to("local").timestamp
                    )

            workfile_data = workfile_entity["data"]
            host_name = workfile_data.get("host_name")
            version = workfile_data.get("version")
            attrib = workfile_entity.get("attrib") or {}
            description = attrib.get("description") or ""
            description = _ignore_auto_generated_description(description)

            items.append(WorkfileItem(
                workfile_id=workfile_entity["id"],
                filename=os.path.basename(rootless_path),
                rootless_path=rootless_path,
                exists=exists,
                host_name=host_name,
                icon=host_icons.get(host_name),
                version=version,
                updated_at_time=mod_time,
                file_size=file_size,
                updated_by=workfile_entity.get("updatedBy"),
                description=description,
            ))
        cache.update_data(items)
        return items

    def _get_host_icons(self, project_name: str) -> dict[str, str]:
        try:
            return self._controller.get_app_host_icons(project_name)
        except Exception:
            self._log.warning("Failed to get host icons", exc_info=True)
        return {}
