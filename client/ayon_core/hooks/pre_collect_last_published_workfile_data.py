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

        launch_info = get_launch_workfile_info(
            project_name,
            host_name,
            task_entity["id"],
            task_entity=task_entity,
            project_settings=self.data["project_settings"],
            last_workfile_path=self.data["last_workfile_path"],
        )
        self.data["launch_workfile_info"] = launch_info
        if not launch_info.use_last_published_workfile:
            return

        self.data["copy_last_published_workfile_enabled"] = True
