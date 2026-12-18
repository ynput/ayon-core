"""Copy last published workfile into local work directory."""

from pathlib import Path
import shutil
from ayon_applications import PreLaunchHook, LaunchTypes
from ayon_core.pipeline import get_representation_path
from ayon_core.pipeline.workfile import (
    find_workfile_rootless_path,
    get_workfile_template_key,
    save_workfile_info,
)


class CopyLastPublishedWorkfile(PreLaunchHook):
    """Copy the found published workfile and update launch context paths."""

    order = 5
    launch_types = {LaunchTypes.local}

    def execute(self):
        if not self.data.get("copy_last_published_workfile_enabled"):
            return

        representation_entity = self.data["last_published_workfile_info"]
        if not representation_entity:
            return

        project_name = self.data["project_name"]
        host_name = self.application.host_name
        folder_entity = self.data["folder_entity"]
        task_entity = self.data["task_entity"]
        anatomy = self.data["anatomy"]
        project_settings = self.data["project_settings"]
        launch_info = self.data["launch_workfile_info"]
        last_workfile_path = launch_info.last_workfile_path
        if not last_workfile_path:
            return

        source_path = Path(
            get_representation_path(
                project_name,
                representation_entity,
                anatomy=anatomy,
            )
        )
        if not source_path.exists():
            return

        local_path = Path(last_workfile_path).resolve()
        published_version = representation_entity["context"]["version"]
        dst_path = self._get_published_workfile_path(
            project_name,
            host_name,
            task_entity,
            source_path,
            local_path,
            published_version + 1,
            anatomy,
            project_settings,
        )

        existing_path = local_path if local_path.exists() else dst_path
        if existing_path.exists():
            published_mtime = source_path.stat().st_mtime
            local_mtime = existing_path.stat().st_mtime
            if published_mtime <= local_mtime:
                self.log.debug(
                    "Latest local workfile is newer than last published; "
                    "skipping copy."
                )
                return

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, dst_path)

        rootless_path = find_workfile_rootless_path(
            str(dst_path),
            project_name,
            folder_entity,
            task_entity,
            host_name,
            project_settings=project_settings,
            anatomy=anatomy,
        )
        save_workfile_info(
            project_name,
            task_entity["id"],
            rootless_path,
            host_name,
        )
        self.log.info(f"Copied last published workfile to {dst_path}")

        launch_info.last_workfile_path = dst_path.as_posix()
        self.data["last_workfile_path"] = dst_path.as_posix()
        self.data["env"]["AYON_LAST_WORKFILE"] = dst_path.as_posix()

    def _get_published_workfile_path(
        self,
        project_name,
        host_name,
        task_entity,
        source_path,
        last_workfile_path,
        version,
        anatomy,
        project_settings,
    ):
        """Get path for the copied published workfile."""
        template_data = dict(self.data["workdir_data"])
        template_data["version"] = version
        template_data["ext"] = source_path.suffix.lstrip(".")
        template_key = get_workfile_template_key(
            project_name,
            task_entity["taskType"],
            host_name,
            project_settings=project_settings,
        )
        filename = anatomy.get_template_item(
            "work", template_key, "file"
        ).format_strict(template_data)
        return last_workfile_path.with_name(str(filename))
