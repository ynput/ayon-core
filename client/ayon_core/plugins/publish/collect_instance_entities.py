"""
Requires:
    context  -> projectName
    context  -> projectEntity
    instance -> folderPath
    instance -> task

Provides:
    instance -> projectEntity
    instance -> folderEntity
    instance -> taskEntity

Entities are taken from the CreateContext cache when the publish was started
    from a CreateContext (e.g. Publisher).
"""
from __future__ import annotations

import copy
import collections
from typing import TYPE_CHECKING, Any

import pyblish.api
import ayon_api


if TYPE_CHECKING:
    from ayon_core.pipeline.create import CreateContext


class CollectInstanceEntities(pyblish.api.ContextPlugin):
    """Collect instance entities based on their context.

    Plugin is running for all instances on context even not active instances.

    Logic was separated from CollectInstanceAnatomy data to run the logic
        earlier. Instances that don't have set 'folderPath' will be skipped.
        If there is a plugin adding or changing entities after this plugin
        they should make sure that correct entities are filled. Collect
        anatomy instance data plugin can do that but it runs later.
    """

    order = pyblish.api.CollectorOrder - 0.4
    label = "Collect Instance entities"

    def process(self, context):
        self.log.debug("Collecting entities for all instances.")
        self.fill_project_entity(context)
        self.fill_folder_entities(context)
        self.fill_task_entities(context)

    def fill_project_entity(self, context):
        project_entity = context.data.get("projectEntity")
        if not project_entity:
            project_name = context.data["projectName"]
            project_entity = ayon_api.get_project(project_name)
            context.data["projectEntity"] = project_entity

        for instance in context:
            instance.data["projectEntity"] = project_entity

    def fill_folder_entities(self, context):
        self.log.debug("Fetching folder entities for instances.")

        project_name = context.data["projectName"]
        context_folder_entity = context.data.get("folderEntity")
        context_folder_path = None
        if context_folder_entity:
            context_folder_path = context_folder_entity["path"]

        instances_missing_folder = collections.defaultdict(list)
        for instance in context:
            instance_folder_entity = instance.data.get("folderEntity")
            instance_folder_path = instance.data.get("folderPath")

            # There is possibility that folderEntity on instance is set
            if (
                instance_folder_entity
                and instance_folder_entity["path"] == instance_folder_path
            ):
                continue

            if not instance_folder_path:
                continue

            # Check if folder path is the same as what is in context
            # - they may be different, e.g. during editorial publishing
            if (
                context_folder_path
                and context_folder_path == instance_folder_path
            ):
                instance.data["folderEntity"] = context_folder_entity

            else:
                instances_missing_folder[instance_folder_path].append(
                    instance
                )

        if not instances_missing_folder:
            self.log.debug("All instances already had right folder entity.")
            return

        folder_paths = set(instances_missing_folder.keys())
        joined_folder_paths = ", ".join(
            [f"\"{path}\"" for path in folder_paths]
        )
        self.log.debug(
            f"Fetching folder entities with paths: {joined_folder_paths}"
        )

        create_context = context.data.get("create_context")
        if create_context is not None:
            # Copy so publish plugins can't change CreateContext cache
            folder_entities_by_path = {
                folder_path: copy.deepcopy(folder_entity)
                for folder_path, folder_entity in (
                    create_context.get_folder_entities(folder_paths).items()
                )
                if folder_entity is not None
            }
        else:
            folder_entities_by_path = {
                folder_entity["path"]: folder_entity
                for folder_entity in ayon_api.get_folders(
                    project_name, folder_paths=folder_paths
                )
            }

        not_found_instances_by_path = {}
        for folder_path, instances in instances_missing_folder.items():
            folder_entity = folder_entities_by_path.get(folder_path)
            if not folder_entity:
                not_found_instances_by_path[folder_path] = instances
                continue

            for instance in instances:
                instance.data["folderEntity"] = folder_entity

        self._log_not_found_entities("folder", not_found_instances_by_path)

    def fill_task_entities(self, context):
        self.log.debug("Fetching task entities for instances.")
        project_name = context.data["projectName"]

        context_folder_entity = context.data.get("folderEntity")
        context_folder_id = None
        if context_folder_entity:
            context_folder_id = context_folder_entity["id"]
        context_task_entity = context.data.get("taskEntity")
        context_task_name = None
        if context_task_entity:
            context_task_name = context_task_entity["name"]

        instances_missing_task = {}
        folder_path_by_id = {}
        for instance in context:
            task_entity = instance.data.get("taskEntity")
            # Make sure 'taskEntity' key is available in 'instance.data'
            if task_entity is None:
                instance.data["taskEntity"] = None

            # Skip instances without task
            task_name = instance.data.get("task")
            if not task_name:
                continue

            # Skip instances without available folder entity
            folder_entity = instance.data.get("folderEntity")
            # Skip if instance does not have filled folder entity
            if not folder_entity:
                continue

            folder_id = folder_entity["id"]
            folder_path_by_id[folder_id] = folder_entity["path"]

            # There is possibility that taskEntity on instance is set
            if task_entity:
                task_parent_id = task_entity["folderId"]
                instance_task_name = task_entity["name"]
                if (
                    folder_id == task_parent_id
                    and instance_task_name == task_name
                ):
                    continue

            # Check if folder path is the same as what is in context
            # - they may be different, e.g. in NukeStudio
            if (
                context_folder_id == folder_id
                and context_task_name == task_name
            ):
                instance.data["taskEntity"] = context_task_entity
                continue

            by_folder_id = instances_missing_task.setdefault(folder_id, {})
            by_task_name = by_folder_id.setdefault(task_name, [])
            by_task_name.append(instance)

        if not instances_missing_task:
            self.log.debug("All instances already had right task entity.")
            return

        self.log.debug("Fetching task entities")

        all_folder_ids = set(instances_missing_task.keys())
        all_task_names = set()
        for per_task in instances_missing_task.values():
            all_task_names |= set(per_task.keys())
        all_task_names.discard(None)

        task_entities = []
        create_context = context.data.get("create_context")
        if create_context is not None:
            task_entities = self._get_create_context_task_entities(
                create_context,
                {
                    folder_path_by_id[folder_id]: set(by_task_name)
                    for folder_id, by_task_name in (
                        instances_missing_task.items()
                    )
                },
            )
        elif all_task_names:
            task_entities = ayon_api.get_tasks(
                project_name,
                folder_ids=all_folder_ids,
                task_names=all_task_names
            )
        task_entity_by_ids = {}
        for task_entity in task_entities:
            folder_id = task_entity["folderId"]
            task_name = task_entity["name"]
            by_folder_id = task_entity_by_ids.setdefault(folder_id, {})
            by_folder_id[task_name] = task_entity

        not_found_instances_by_path = {}
        for folder_id, by_task in instances_missing_task.items():
            for task_name, instances in by_task.items():
                task_entity = (
                    task_entity_by_ids
                    .get(folder_id, {})
                    .get(task_name)
                )
                if task_name and not task_entity:
                    folder_path = folder_path_by_id[folder_id]
                    task_path = "/".join([folder_path, task_name])
                    not_found_instances_by_path[task_path] = instances

                for instance in instances:
                    instance.data["taskEntity"] = task_entity

        self._log_not_found_entities("task", not_found_instances_by_path)

    def _log_not_found_entities(
        self,
        entity_type: str,
        instances_by_path: dict[str, list[pyblish.api.Instance]],
    ) -> None:
        """Log paths of entities that were not found.

        Entities of instances with promised context may not exist yet,
            e.g. editorial creates them during publishing, so those are
            logged as debug instead of a warning.

        Args:
            entity_type (str): Entity type used in the message.
            instances_by_path (dict[str, list[pyblish.api.Instance]]):
                Instances by path of entity that was not found.

        """
        missing_paths = []
        promised_paths = []
        for path, instances in instances_by_path.items():
            if all(
                instance.data.get("transientData", {}).get(
                    "has_promised_context", False
                )
                for instance in instances
            ):
                promised_paths.append(path)
            else:
                missing_paths.append(path)

        if missing_paths:
            joined_paths = ", ".join(f"\"{path}\"" for path in missing_paths)
            self.log.warning(
                f"{entity_type.capitalize()} entities not found for paths"
                f" {joined_paths}."
            )

        if promised_paths:
            joined_paths = ", ".join(f"\"{path}\"" for path in promised_paths)
            self.log.debug(
                f"{entity_type.capitalize()} entities not found for paths"
                f" {joined_paths} (instances have promised context)."
            )

    def _get_create_context_task_entities(
        self,
        create_context: CreateContext,
        task_names_by_folder_path: dict[str, set[str]],
    ) -> list[dict[str, Any]]:
        """Get copies of task entities from CreateContext cache.

        Args:
            create_context (CreateContext): CreateContext with cached
                entities.
            task_names_by_folder_path (dict[str, set[str]]): Task names
                by folder path.

        Returns:
            list[dict[str, Any]]: Found task entities.

        """
        task_entities_by_folder_path = create_context.get_task_entities(
            task_names_by_folder_path
        )
        output = []
        for folder_path, task_names in task_names_by_folder_path.items():
            task_entities_by_name = (
                task_entities_by_folder_path.get(folder_path) or {}
            )
            for task_name in task_names:
                task_entity = task_entities_by_name.get(task_name)
                if task_entity is not None:
                    # Copy so publish plugins can't change CreateContext
                    #   cache
                    output.append(copy.deepcopy(task_entity))
        return output
