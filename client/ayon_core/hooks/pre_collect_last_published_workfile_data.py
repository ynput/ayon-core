"""Collect launch-context data for published workfile copy flow."""

from ayon_applications import PreLaunchHook, LaunchTypes
from ayon_core.pipeline.workfile import get_launch_workfile_info


class CollectLastPublishedWorkfileData(PreLaunchHook):
    """Collect settings and extension inputs for published workfile copy."""

    order = 5 - 0.2  # Before FindLastPublishedWorkfileRepresentation
    launch_types = {LaunchTypes.local}

    def execute(self):
        if self.data.get("workfile_path") or not self.data[
            "start_last_workfile"
        ]:
            return

        task_entity = self.data["task_entity"]
        project_name = self.data["project_name"]
        host_name = self.application.host_name
        host_addon = self.addons_manager.get_host_addon(host_name)
        extensions = host_addon.get_workfile_extensions()

        launch_info = get_launch_workfile_info(
            project_name,
            task_entity["id"],
            host_name,
            extensions,
        )
        self.data["launch_workfile_info"] = launch_info
        if not launch_info.use_last_published_workfile:
            return

        self.data["copy_last_published_workfile_enabled"] = True
