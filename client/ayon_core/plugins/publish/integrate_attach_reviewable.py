import copy
import os
import shutil

import pyblish.api

from ayon_core.lib import EnumDef
from ayon_core.pipeline import OptionalPyblishPluginMixin, PublishError
from ayon_core.pipeline import get_temp_dir
from ayon_core.pipeline.publish.lib import add_repre_files_for_cleanup


class AttachReviewables(
    pyblish.api.InstancePlugin, OptionalPyblishPluginMixin
):
    """Copy extracted review representations to target instances."""

    families = ["render", "review"]
    order = pyblish.api.ExtractorOrder + 0.025
    label = "Attach reviewables"
    settings_category = "core"

    def process(self, instance):
        """Attach review representations after review extraction."""
        attach_to = self.get_attr_values_from_data(instance.data).get(
            "attach", []
        )
        if not attach_to:
            return

        representations = [
            repre
            for repre in instance.data.get("representations", [])
            if set(repre.get("tags") or [])
            & {"review", "webreview", "thumbnail", "need_thumbnail"}
        ]
        if not representations:
            self.log.debug(
                "Reviewable has no extracted representations to attach."
            )
            return

        target_instances = self._get_target_instances(instance, attach_to)
        if not target_instances:
            return

        cleanup_paths = instance.context.data.setdefault(
            "cleanupFullPaths", []
        )
        cleanup_paths_before = set(cleanup_paths)
        copied_by_target = []
        try:
            for target_instance in target_instances:
                copied_by_target.append((
                    target_instance,
                    self._copy_representations(
                        instance, target_instance, representations
                    ),
                ))
        except Exception:
            for path in set(cleanup_paths) - cleanup_paths_before:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                cleanup_paths.remove(path)
            raise

        for target_instance, copied_representations in copied_by_target:
            target_instance.data.setdefault(
                "representations", []
            ).extend(copied_representations)
            for key in ("slateFrames", "slateFrame"):
                if key in instance.data and key not in target_instance.data:
                    target_instance.data[key] = copy.deepcopy(
                        instance.data[key]
                    )

        for representation in representations:
            instance.data["representations"].remove(representation)
        if not instance.data["representations"]:
            instance.data["integrate"] = False

    def _get_target_instances(self, instance, attach_to):
        target_instances = []
        for target_id in attach_to:
            target_instance = next(
                (
                    candidate
                    for candidate in instance.context
                    if candidate.data.get("instance_id") == target_id
                ),
                None,
            )
            if target_instance is None:
                self.log.warning(
                    "Attached instance id '%s' was not found in context.",
                    target_id,
                )
                continue
            if not target_instance.data.get("active", True):
                continue
            if not target_instance.data.get("publish", True):
                continue
            if target_instance.data.get("farm"):
                self.log.warning(
                    "Attaching to farm instances is not supported yet."
                )
                continue
            target_instances.append(target_instance)
        return target_instances

    def _copy_representations(
        self, source_instance, target_instance, representations
    ):
        copied_representations = []
        project_name = source_instance.context.data["projectName"]

        for representation in representations:
            files = representation.get("files")
            if not files:
                raise PublishError(
                    "Cannot attach representation without files: {}".format(
                        representation.get("name", "<unnamed>")
                    )
                )

            source_staging_dir = (
                representation.get("stagingDir")
                or source_instance.data.get("stagingDir")
            )
            source_files = files if isinstance(files, (list, tuple)) else [
                files
            ]
            source_paths = []
            target_filenames = set()
            for filename in source_files:
                source_path = filename
                if not os.path.isabs(filename):
                    if not source_staging_dir:
                        raise PublishError(
                            "Cannot attach representation without a staging "
                            "directory: {}".format(filename)
                        )
                    source_path = os.path.join(source_staging_dir, filename)
                if not os.path.isfile(source_path):
                    raise PublishError(
                        "Cannot attach representation because source file "
                        "is missing: {}".format(source_path)
                    )
                source_paths.append(source_path)
                target_filename = (
                    os.path.basename(filename)
                    if os.path.isabs(filename)
                    else os.path.normpath(filename)
                )
                if target_filename in target_filenames:
                    raise PublishError(
                        "Cannot attach representation because multiple "
                        "files have the same staging filename: {}".format(
                            target_filename
                        )
                    )
                target_filenames.add(target_filename)

            target_staging_dir = get_temp_dir(
                project_name=project_name,
                prefix="ay_attach_",
                use_local_temp=True,
            )
            copied = copy.deepcopy(representation)
            copied["stagingDir"] = target_staging_dir
            copied["stagingDir_persistent"] = False
            for repre_key, instance_key in (
                ("reviewFrameStart", "frameStart"),
                ("reviewFrameEnd", "frameEnd"),
                ("reviewHandleStart", "handleStart"),
                ("reviewHandleEnd", "handleEnd"),
            ):
                if (
                    repre_key not in copied
                    and instance_key in source_instance.data
                ):
                    copied[repre_key] = source_instance.data[instance_key]
            source_instance.context.data.setdefault(
                "cleanupFullPaths", []
            ).append(target_staging_dir)

            copied_files = []
            for source_path, filename in zip(source_paths, source_files):
                target_filename = (
                    os.path.basename(filename)
                    if os.path.isabs(filename)
                    else os.path.normpath(filename)
                )
                target_path = os.path.abspath(
                    os.path.join(target_staging_dir, target_filename)
                )
                target_root = os.path.abspath(target_staging_dir)
                try:
                    is_inside = os.path.commonpath(
                        (target_root, target_path)
                    ) == target_root
                except ValueError:
                    is_inside = False
                if not is_inside:
                    raise PublishError(
                        "Attached filename escapes its staging directory: "
                        "{}".format(filename)
                    )
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                shutil.copy2(source_path, target_path)
                copied_files.append(os.path.relpath(target_path, target_root))

            if isinstance(files, tuple):
                copied["files"] = tuple(copied_files)
            elif isinstance(files, list):
                copied["files"] = copied_files
            else:
                copied["files"] = copied_files[0]

            if copied.get("sequence_file") and os.path.isabs(
                copied["sequence_file"]
            ):
                copied["sequence_file"] = os.path.basename(
                    copied["sequence_file"]
                )
            add_repre_files_for_cleanup(target_instance, copied)
            copied_representations.append(copied)

        return copied_representations

    @classmethod
    def get_attr_defs_for_instance(cls, create_context, instance):
        if not cls.instance_matches_plugin_families(instance):
            return []

        items = []
        for other_instance in create_context.instances:
            if other_instance == instance:
                continue
            if other_instance.product_base_type in cls.families:
                continue
            items.append({
                "label": other_instance.label,
                "value": str(other_instance.id),
            })

        return [
            EnumDef(
                "attach",
                label="Attach reviewable",
                multiselection=True,
                items=items,
                tooltip="Attach this reviewable to another instance",
            )
        ]
