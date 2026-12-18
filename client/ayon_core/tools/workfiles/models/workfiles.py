from __future__ import annotations
import os
import copy
import platform
import typing
from typing import Any

import ayon_api

from ayon_core.lib import (
    get_ayon_username,
    NestedCacheItem,
    CacheItem,
    Logger,
)
from ayon_core.host import (
    IWorkfileHost,
    WorkfileInfo,
    PublishedWorkfileInfo,
    WorkfileError,
)
from ayon_core.host.interfaces import (
    OpenWorkfileOptionalData,
    ListWorkfilesOptionalData,
    ListPublishedWorkfilesOptionalData,
    SaveWorkfileOptionalData,
    CopyPublishedWorkfileOptionalData,
)
from ayon_core.pipeline.template_data import (
    get_template_data,
    get_task_template_data,
    get_folder_template_data,
)
from ayon_core.pipeline.workfile import (
    get_workdir_with_workdir_data,
    get_workfile_template_key,
    get_workfile_custom_keys,
    resolve_workfile_custom_data,
    save_workfile_info,
)
from ayon_core.pipeline.workfile.task_usage import (
    acknowledge_task_usage_items,
    get_task_usage_settings,
    get_other_users_task_usage_items,
)
from ayon_core.pipeline.version_start import get_versioning_start
from ayon_core.tools.workfiles.abstract import (
    WorkareaFilepathResult,
    PublishedWorkfileWrap,
    AbstractWorkfilesBackend,
)

if typing.TYPE_CHECKING:
    from ayon_core.pipeline.anatomy import Anatomy, AnatomyTemplateResult
    from ayon_core.pipeline.workfile.task_usage import TaskUsageItem


class WorkfilesModel:
    """Workfiles model."""

    def __init__(
        self,
        host: IWorkfileHost,
        controller: AbstractWorkfilesBackend
    ) -> None:
        self._host: IWorkfileHost = host
        self._controller: AbstractWorkfilesBackend = controller

        self._log = Logger.get_logger("WorkfilesModel")
        extensions = None
        if controller.is_host_valid():
            extensions = controller.get_workfile_save_extensions()
        self._extensions: list[str] | None = extensions

        self._current_username: str | None = None

        # Workarea
        self._base_data: dict[str, Any] | None = None
        self._fill_data_by_folder_id: dict[str, dict[str, Any]] = {}
        self._task_data_by_folder_id: dict[str, dict[str, Any]] = {}
        self._workdir_by_context: dict[str, dict[str, str]] = {}
        self._workarea_file_items_mapping: dict[str, dict] = {}
        self._workarea_file_items_cache = NestedCacheItem(
            levels=1, default_factory=list
        )

        # Published workfiles
        self._repre_by_id: dict[str, dict[str, Any]] = {}
        self._version_comment_by_id: dict[str, str | None] = {}
        self._published_workfile_items_cache = NestedCacheItem(
            levels=1, default_factory=list
        )

        # Entities
        self._workfile_entities_by_task_id: dict[str, list[dict[str, Any]]] = {}  # noqa: E501

    def reset(self):
        self._base_data = None
        self._fill_data_by_folder_id = {}
        self._task_data_by_folder_id = {}
        self._workdir_by_context = {}
        self._workarea_file_items_mapping = {}
        self._workarea_file_items_cache.reset()

        self._repre_by_id = {}
        self._version_comment_by_id = {}
        self._published_workfile_items_cache.reset()

        self._workfile_entities_by_task_id = {}

    # Host functionality
    def get_current_workfile(self) -> str | None:
        return self._host.get_current_workfile()

    def get_task_usage_items(self, task_id: str) -> list[TaskUsageItem]:
        """Sessions of other users that are working on a task.

        Args:
            task_id (str): Task id.

        Returns:
            list[TaskUsageItem]: Sessions of other users working on the
                task. Empty list if the notification is not enabled for
                the task or the user did confirm all the sessions.

        """
        project_name = self._controller.get_current_project_name()
        try:
            task_entity = self._controller.get_task_entity(
                project_name, task_id
            )
            settings = get_task_usage_settings(
                project_name,
                self._host.name,
                task_entity["taskType"],
                task_entity["name"],
                project_settings=self._controller.project_settings,
            )
            if not settings.enabled:
                return []
            return get_other_users_task_usage_items(
                project_name, task_id
            )
        except Exception:
            self._log.warning(
                "Failed to receive task in-use information.", exc_info=True
            )
        return []

    def confirm_task_usage_items(
        self, task_id: str, items: list[TaskUsageItem]
    ) -> None:
        acknowledge_task_usage_items(task_id, items)

    def open_workfile(
        self, folder_id: str, task_id: str, filepath: str
    ) -> None:
        self._emit_event("open_workfile.started")

        failed = False
        error_message = None
        try:
            self._open_workfile(folder_id, task_id, filepath)

        except WorkfileError as exc:
            failed = True
            error_message = str(exc)
            self._log.warning(f"Open of workfile failed: {exc}")

        except Exception:
            failed = True
            self._log.warning("Open of workfile failed", exc_info=True)

        self._emit_event(
            "open_workfile.finished",
            {"failed": failed, "error_message": error_message},
        )

    def save_current_workfile(self) -> None:
        current_file = self.get_current_workfile()
        self._host.save_workfile(current_file)

    def save_as_workfile(
        self,
        folder_id: str,
        task_id: str,
        rootless_workdir: str,
        workdir: str,
        filename: str,
        version: int,
        comment: str | None,
        description: str | None,
        custom_data: dict[str, Any] | None = None,
    ) -> None:
        self._emit_event("save_as.started")

        filepath = os.path.join(workdir, filename)
        rootless_path = f"{rootless_workdir}/{filename}"
        project_name = self._controller.get_current_project_name()
        project_entity = self._controller.get_project_entity(project_name)
        folder_entity = self._controller.get_folder_entity(
            project_name, folder_id
        )
        task_entity = self._controller.get_task_entity(
            project_name, task_id
        )

        prepared_data = SaveWorkfileOptionalData(
            project_entity=project_entity,
            anatomy=self._controller.project_anatomy,
            project_settings=self._controller.project_settings,
            rootless_path=rootless_path,
            workfile_entities=self.get_workfile_entities(task_id),
            custom_data=custom_data,
        )
        failed = False
        error_message = None
        try:
            self._host.save_workfile_with_context(
                filepath,
                folder_entity,
                task_entity,
                version=version,
                comment=comment,
                description=description,
                prepared_data=prepared_data,
            )
            self._update_workfile_info(
                task_id, rootless_path, description
            )

        except WorkfileError as exc:
            failed = True
            error_message = str(exc)
            self._log.warning(f"Save as failed: {exc}")

        except Exception:
            failed = True
            self._log.warning("Save as failed", exc_info=True)

        self._emit_event(
            "save_as.finished",
            {"failed": failed, "error_message": error_message},
        )

    def copy_workfile_representation(
        self,
        representation_id: str,
        representation_filepath: str,
        folder_id: str,
        task_id: str,
        workdir: str,
        filename: str,
        rootless_workdir: str,
        version: int,
        comment: str | None,
        description: str | None,
        custom_data: dict[str, Any] | None = None,
    ) -> None:
        self._emit_event("copy_representation.started")

        project_name = self._project_name
        project_entity = self._controller.get_project_entity(project_name)
        folder_entity = self._controller.get_folder_entity(
            project_name, folder_id
        )
        task_entity = self._controller.get_task_entity(
            project_name, task_id
        )
        repre_entity = self._repre_by_id.get(representation_id)
        dst_filepath = os.path.join(workdir, filename)
        rootless_path = f"{rootless_workdir}/{filename}"

        prepared_data = CopyPublishedWorkfileOptionalData(
            project_entity=project_entity,
            anatomy=self._controller.project_anatomy,
            project_settings=self._controller.project_settings,
            rootless_path=rootless_path,
            src_representation_path=representation_filepath,
            workfile_entities=self.get_workfile_entities(task_id),
            src_anatomy=self._controller.project_anatomy,
            custom_data=custom_data,
        )
        failed = False
        error_message = None
        try:
            self._host.copy_workfile_representation(
                project_name,
                repre_entity,
                dst_filepath,
                folder_entity,
                task_entity,
                version=version,
                comment=comment,
                description=description,
                prepared_data=prepared_data,
            )
            self._update_workfile_info(
                task_id, rootless_path, description
            )

        except WorkfileError as exc:
            failed = True
            error_message = str(exc)
            self._log.warning(
                f"Copy of workfile representation failed: {exc}"
            )

        except Exception:
            failed = True
            self._log.warning(
                "Copy of workfile representation failed", exc_info=True
            )

        self._emit_event(
            "copy_representation.finished",
            {"failed": failed, "error_message": error_message},
        )

    def get_workfile_entities(
        self, task_id: str | None
    ) -> list[dict[str, Any]]:
        if not task_id:
            return []
        workfile_entities = self._workfile_entities_by_task_id.get(task_id)
        if workfile_entities is None:
            workfile_entities = list(ayon_api.get_workfiles_info(
                self._project_name,
                task_ids=[task_id],
            ))
            self._workfile_entities_by_task_id[task_id] = workfile_entities
        return workfile_entities

    def get_workfile_info(
        self,
        folder_id: str | None,
        task_id: str | None,
        rootless_path: str | None,
    ) -> WorkfileInfo | None:
        if not folder_id or not task_id or not rootless_path:
            return None

        mapping = self._workarea_file_items_mapping.get(task_id)
        if mapping is None:
            self._cache_file_items(folder_id, task_id)
            mapping = self._workarea_file_items_mapping[task_id]
        return mapping.get(rootless_path)

    def get_published_representation_entity(
        self, folder_id: str | None, representation_id: str | None
    ) -> dict[str, Any] | None:
        """Representation entity of a published workfile.

        Published workfiles of the folder are listed if they are not
            cached or the cache is outdated.

        Args:
            folder_id (str | None): Folder id.
            representation_id (str | None): Representation id.

        Returns:
            dict[str, Any] | None: Representation entity or None if is not
                found.

        """
        if not folder_id or not representation_id:
            return None
        # Make sure published workfiles of the folder are cached
        self.get_published_file_items(folder_id, None)
        return self._repre_by_id.get(representation_id)

    def save_workfile_info(
        self,
        task_id: str,
        rootless_path: str,
        version: int | None,
        comment: str | None,
        description: str | None,
    ) -> None:
        self._save_workfile_info(
            task_id,
            rootless_path,
            version,
            comment,
            description,
        )
        if description is not None:
            self._update_file_description(
                task_id, rootless_path, description
            )

    def get_workarea_dir_by_context(
        self, folder_id: str | None, task_id: str | None
    ) -> str | None:
        """Workarea dir for passed context.

        The directory path is based on project anatomy templates.

        Args:
            folder_id (str | None): Folder id.
            task_id (str | None): Task id.

        Returns:
            str | None: Workarea dir path or None for invalid context.

        """
        if not folder_id or not task_id:
            return None
        folder_mapping = self._workdir_by_context.setdefault(folder_id, {})
        workdir = folder_mapping.get(task_id)
        if workdir is not None:
            return workdir

        workdir_data = self._prepare_fill_data(folder_id, task_id)

        workdir = get_workdir_with_workdir_data(
            workdir_data,
            self._project_name,
            anatomy=self._controller.project_anatomy,
        )
        folder_mapping[task_id] = workdir
        return workdir

    def get_workarea_file_items(
        self, folder_id: str | None, task_id: str | None
    ) -> list[WorkfileInfo]:
        """Workfile items for passed context from workarea.

        Args:
            folder_id (str | None): Folder id.
            task_id (str | None): Task id.

        Returns:
            list[WorkfileInfo]: List of file items matching workarea of passed
                context.

        """
        return self._cache_file_items(folder_id, task_id)

    def get_workarea_save_as_data(
        self, folder_id: str | None, task_id: str | None
    ) -> dict[str, Any]:
        folder_entity = None
        task_entity = None
        if folder_id:
            folder_entity = self._controller.get_folder_entity(
                self._project_name, folder_id
            )
            if folder_entity and task_id:
                task_entity = self._controller.get_task_entity(
                    self._project_name, task_id
                )

        if not folder_entity or not task_entity or self._extensions is None:
            return {
                "template_key": None,
                "template_has_version": None,
                "template_has_comment": None,
                "ext": None,
                "workdir": None,
                "rootless_workdir": None,
                "comment": None,
                "comment_hints": None,
                "last_version": None,
                "extensions": None,
                "custom_keys": [],
                "folder_path": None,
                "task_name": None,
            }

        anatomy = self._controller.project_anatomy
        fill_data = self._prepare_fill_data(folder_id, task_id)
        template_key = self._get_template_key(fill_data)

        current_workfile = self._controller.get_current_workfile()
        current_filename = None
        current_ext = None
        if current_workfile:
            current_filename = os.path.basename(current_workfile)
            current_ext = os.path.splitext(current_filename)[1].lower()

        extensions = self._extensions
        if extensions and current_ext not in extensions:
            current_ext = extensions[0]

        workdir = self._get_workdir(anatomy, template_key, fill_data)

        rootless_workdir = workdir.rootless
        if platform.system().lower() == "windows":
            rootless_workdir = rootless_workdir.replace("\\", "/")

        file_template = anatomy.get_template_item(
            "work", template_key, "file"
        )
        file_template_str = file_template.template

        template_has_version = "{version" in file_template_str
        template_has_comment = "{comment" in file_template_str

        file_items = self.get_workarea_file_items(folder_id, task_id)
        comment_hints = set()
        comment = None
        current_item = None
        last_item = None
        for item in file_items:
            filepath = item.filepath
            filename = os.path.basename(filepath)
            if filename == current_filename:
                comment = item.comment
                current_item = item

            if item.comment:
                comment_hints.add(item.comment)

            if item.version is not None and (
                last_item is None or last_item.version < item.version
            ):
                last_item = item
        comment_hints = list(comment_hints)

        last_version = self._get_last_workfile_version(
            file_items, task_entity
        )

        # Custom keys of the template (e.g. '{revision:0>2}')
        # - value is inherited from the current workfile, then from the last
        #   workfile and then the default value is used
        custom_keys = get_workfile_custom_keys(file_template_str, fill_data)
        custom_data = resolve_workfile_custom_data(
            custom_keys,
            current_item.custom_data if current_item else None,
            last_item.custom_data if last_item else None,
        )
        custom_key_items = [
            {
                "key": custom_key.key,
                "label": custom_key.label,
                "is_number": custom_key.is_number,
                "optional": custom_key.optional,
                "before_version": custom_key.before_version,
                "value": custom_data.get(custom_key.key),
            }
            for custom_key in custom_keys
        ]

        return {
            "template_key": template_key,
            "template_has_version": template_has_version,
            "template_has_comment": template_has_comment,
            "ext": current_ext,
            "workdir": workdir,
            "rootless_workdir": rootless_workdir,
            "comment": comment,
            "comment_hints": comment_hints,
            "last_version": last_version,
            "extensions": extensions,
            "custom_keys": custom_key_items,
            "folder_path": folder_entity["path"],
            "task_name": task_entity["name"],
        }

    def fill_workarea_filepath(
        self,
        folder_id: str,
        task_id: str,
        extension: str,
        use_last_version: bool,
        version: int,
        comment: str,
        custom_data: dict[str, Any] | None = None,
    ) -> WorkareaFilepathResult:
        """Fill workarea filepath based on context.

        Args:
            folder_id (str): Folder id.
            task_id (str): Task id.
            extension (str): File extension.
            use_last_version (bool): Use last version.
            version (int): Version number.
            comment (str): Comment.
            custom_data (dict[str, Any] | None): Values of custom keys
                used in the file template.

        Returns:
            WorkareaFilepathResult: Workarea filepath result.

        """
        anatomy = self._controller.project_anatomy
        fill_data = self._prepare_fill_data(folder_id, task_id)

        template_key = self._get_template_key(fill_data)

        workdir = self._get_workdir(anatomy, template_key, fill_data)

        file_template = anatomy.get_template_item(
            "work", template_key, "file"
        )

        if use_last_version:
            file_items = self.get_workarea_file_items(folder_id, task_id)
            task_entity = self._controller.get_task_entity(
                self._project_name, task_id
            )
            version = self._get_last_workfile_version(
                file_items, task_entity
            )
        fill_data["version"] = version
        fill_data["ext"] = extension.lstrip(".")

        if comment:
            fill_data["comment"] = comment

        # Empty values are skipped so the template is not solved if
        #   a required custom key is not filled
        for key, value in (custom_data or {}).items():
            if value is not None and value != "":
                fill_data[key] = value

        filename = file_template.format(fill_data)
        if not filename.solved:
            filename = None

        exists = False
        if filename:
            filepath = os.path.join(workdir, filename)
            exists = os.path.exists(filepath)

        return WorkareaFilepathResult(
            workdir,
            filename,
            exists
        )

    def get_published_file_items(
        self, folder_id: str | None, task_id: str | None
    ) -> list[PublishedWorkfileInfo]:
        """Published workfiles for passed context.

        Args:
            folder_id (str | None): Folder id.
            task_id (str | None): Task id.

        Returns:
            list[PublishedWorkfileInfo]: List of files for published workfiles.

        """
        if not folder_id:
            return []

        cache = self._published_workfile_items_cache[folder_id]
        if not cache.is_valid:
            project_name = self._project_name
            anatomy = self._controller.project_anatomy
            # TODO remove when server >= 1.14.0 is required
            # Backwards compatibility for product base types
            filter_key = "product_base_types"
            if ayon_api.get_server_version_tuple() < (1, 14, 0):
                filter_key = "product_types"
            filter_kwargs = {filter_key: {"workfile"}}
            product_entities = list(ayon_api.get_products(
                project_name,
                folder_ids={folder_id},
                **filter_kwargs,
                fields={"id", "name"}
            ))

            version_entities = []
            product_ids = {product["id"] for product in product_entities}
            if product_ids:
                # Get version docs of products with their families
                version_entities = list(ayon_api.get_versions(
                    project_name,
                    product_ids=product_ids,
                    fields={"id", "author", "taskId", "attrib.comment"},
                ))

            repre_entities = []
            if version_entities:
                repre_entities = list(ayon_api.get_representations(
                    project_name,
                    version_ids={v["id"] for v in version_entities}
                ))

            self._repre_by_id.update({
                repre_entity["id"]: repre_entity
                for repre_entity in repre_entities
            })

            # Map versions by representation ID for easy lookup
            self._version_comment_by_id.update({
                version_entity["id"]: version_entity["attrib"].get("comment")
                for version_entity in version_entities
            })

            project_entity = self._controller.get_project_entity(project_name)

            prepared_data = ListPublishedWorkfilesOptionalData(
                project_entity=project_entity,
                anatomy=anatomy,
                project_settings=self._controller.project_settings,
                product_entities=product_entities,
                version_entities=version_entities,
                repre_entities=repre_entities,
            )
            cache.update_data(self._host.list_published_workfiles(
                project_name,
                folder_id,
                prepared_data=prepared_data,
            ))

        items = cache.get_data()

        if task_id:
            items = [
                item
                for item in items
                if item.task_id == task_id
            ]
        return items

    def get_published_workfile_info(
        self,
        folder_id: str | None,
        representation_id: str | None,
    ) -> PublishedWorkfileWrap:
        """Get published workfile info by representation ID.

        Args:
            folder_id (str | None): Folder id.
            representation_id (str | None): Representation id.

        Returns:
            PublishedWorkfileWrap: Published workfile info or None
                if not found.

        """
        if not representation_id:
            return PublishedWorkfileWrap()

        # Search through all cached published workfile items
        for item in self.get_published_file_items(folder_id, None):
            if item.representation_id == representation_id:
                comment = self._get_published_workfile_version_comment(
                    representation_id
                )
                return PublishedWorkfileWrap(item, comment)
        return PublishedWorkfileWrap()

    @property
    def _project_name(self) -> str:
        return self._controller.get_current_project_name()

    @property
    def _host_name(self) -> str:
        return self._host.name

    def _emit_event(
        self, topic: str, data: dict[str, Any] | None = None
    ) -> None:
        self._controller.emit_event(topic, data, "workfiles")

    def _get_current_username(self) -> str:
        if self._current_username is None:
            self._current_username = get_ayon_username()
        return self._current_username

    def _get_published_workfile_version_comment(
        self, representation_id: str
    ) -> str | None:
        """Get version comment for published workfile.

        Args:
            representation_id (str): Representation id.

        Returns:
            str | None: Version comment or None.

        """
        if not representation_id:
            return None
        repre = self._repre_by_id.get(representation_id)
        if not repre:
            return None
        return self._version_comment_by_id.get(repre["versionId"])

    # --- Host ---
    def _open_workfile(
        self, folder_id: str, task_id: str, filepath: str
    ) -> None:
        # TODO move to workfiles pipeline
        project_name = self._project_name
        project_entity = self._controller.get_project_entity(project_name)
        folder_entity = self._controller.get_folder_entity(
            project_name, folder_id
        )
        task_entity = self._controller.get_task_entity(
            project_name, task_id
        )
        prepared_data = OpenWorkfileOptionalData(
            project_entity=project_entity,
            anatomy=self._controller.project_anatomy,
            project_settings=self._controller.project_settings,
        )
        self._host.open_workfile_with_context(
            filepath, folder_entity, task_entity, prepared_data=prepared_data
        )

    # --- Workarea ---
    def _reset_workarea_file_items(self, task_id: str) -> None:
        cache: CacheItem = self._workarea_file_items_cache[task_id]
        cache.set_invalid()
        self._workarea_file_items_mapping.pop(task_id, None)

    def _get_base_data(self) -> dict[str, Any]:
        if self._base_data is None:
            base_data = get_template_data(
                ayon_api.get_project(self._project_name),
                host_name=self._host_name,
            )
            self._base_data = base_data
        return copy.deepcopy(self._base_data)

    def _get_folder_data(self, folder_id: str) -> dict[str, Any]:
        fill_data = self._fill_data_by_folder_id.get(folder_id)
        if fill_data is None:
            folder = self._controller.get_folder_entity(
                self._project_name, folder_id
            )
            fill_data = get_folder_template_data(folder, self._project_name)
            self._fill_data_by_folder_id[folder_id] = fill_data
        return copy.deepcopy(fill_data)

    def _get_task_data(
        self,
        project_entity: dict[str, Any],
        folder_id: str,
        task_id: str
    ) -> dict[str, Any]:
        task_data = self._task_data_by_folder_id.setdefault(folder_id, {})
        if task_id not in task_data:
            task_entity = self._controller.get_task_entity(
                self._project_name, task_id
            )
            if task_entity:
                task_data[task_id] = get_task_template_data(
                    project_entity, task_entity
                )
        return copy.deepcopy(task_data[task_id])

    def _prepare_fill_data(
        self, folder_id: str, task_id: str
    ) -> dict[str, Any]:
        if not folder_id or not task_id:
            return {}

        base_data = self._get_base_data()
        project_name = base_data["project"]["name"]
        folder_data = self._get_folder_data(folder_id)
        project_entity = self._controller.get_project_entity(project_name)
        task_data = self._get_task_data(project_entity, folder_id, task_id)

        base_data.update(folder_data)
        base_data.update(task_data)

        return base_data

    def _cache_file_items(
        self, folder_id: str | None, task_id: str | None
    ) -> list[WorkfileInfo]:
        if not folder_id or not task_id:
            return []

        cache: CacheItem = self._workarea_file_items_cache[task_id]
        if cache.is_valid:
            return cache.get_data()

        project_entity = self._controller.get_project_entity(
            self._project_name
        )
        folder_entity = self._controller.get_folder_entity(
            self._project_name, folder_id
        )
        task_entity = self._controller.get_task_entity(
            self._project_name, task_id
        )
        anatomy = self._controller.project_anatomy
        project_settings = self._controller.project_settings
        workfile_entities = self._controller.get_workfile_entities(task_id)

        fill_data = self._prepare_fill_data(folder_id, task_id)
        template_key = self._get_template_key(fill_data)

        prepared_data = ListWorkfilesOptionalData(
            project_entity=project_entity,
            anatomy=anatomy,
            project_settings=project_settings,
            template_key=template_key,
            workfile_entities=workfile_entities,
        )

        items = self._host.list_workfiles(
            self._project_name,
            folder_entity,
            task_entity,
            prepared_data=prepared_data,
        )
        cache.update_data(items)

        # Cache items by entity ids and rootless path
        self._workarea_file_items_mapping[task_id] = {
            item.rootless_path: item
            for item in items
        }

        return items

    def _get_template_key(self, fill_data: dict[str, Any]) -> str:
        task_type = fill_data.get("task", {}).get("type")
        # TODO cache
        return get_workfile_template_key(
            self._project_name,
            task_type,
            self._host_name,
            project_settings=self._controller.project_settings,
        )

    def _get_last_workfile_version(
        self, file_items: list[WorkfileInfo], task_entity: dict[str, Any]
    ) -> int:
        """

        Todos:
            Validate if logic of this function is correct. It does return
                last version + 1 which might be wrong.

        Args:
            file_items (list[WorkfileInfo]): Workfile items.
            task_entity (dict[str, Any]): Task entity.

        Returns:
            int: Next workfile version.

        """
        versions = {
            item.version
            for item in file_items
            if item.version is not None
        }
        if versions:
            return max(versions) + 1

        return get_versioning_start(
            self._project_name,
            self._host_name,
            task_name=task_entity["name"],
            task_type=task_entity["taskType"],
            product_base_type="workfile",
            project_settings=self._controller.project_settings,
        )

    def _get_workdir(
        self, anatomy: Anatomy, template_key: str, fill_data: dict[str, Any]
    ) -> AnatomyTemplateResult:
        directory_template = anatomy.get_template_item(
            "work", template_key, "directory"
        )
        return directory_template.format_strict(fill_data).normalized()

    def _update_workfile_info(
        self,
        task_id: str,
        rootless_path: str,
        description: str,
    ) -> None:
        self._update_file_description(task_id, rootless_path, description)
        self._reset_workarea_file_items(task_id)

        # Update workfile entity cache if are cached
        if task_id in self._workfile_entities_by_task_id:
            workfile_entities = self.get_workfile_entities(task_id)

            target_workfile_entity = None
            for workfile_entity in workfile_entities:
                if rootless_path == workfile_entity["path"]:
                    target_workfile_entity = workfile_entity
                    break

            if target_workfile_entity is None:
                self._workfile_entities_by_task_id.pop(task_id, None)
                self.get_workfile_entities(task_id)
            else:
                target_workfile_entity["attrib"]["description"] = description

    def _update_file_description(
        self, task_id: str, rootless_path: str, description: str
    ) -> None:
        mapping = self._workarea_file_items_mapping.get(task_id)
        if not mapping:
            return
        item = mapping.get(rootless_path)
        if item is not None:
            item.description = description

    # --- Workfile entities ---
    def _save_workfile_info(
        self,
        task_id: str,
        rootless_path: str,
        version: int | None,
        comment: str | None,
        description: str | None,
    ) -> None:
        workfile_entity = save_workfile_info(
            self._controller.get_current_project_name(),
            task_id,
            rootless_path,
            self._controller.get_host_name(),
            version=version,
            comment=comment,
            description=description,
            workfile_entities=self.get_workfile_entities(task_id),
        )
        # Update cache
        workfile_entities = self.get_workfile_entities(task_id)
        match_idx = None
        for idx, entity in enumerate(workfile_entities):
            if entity["id"] == workfile_entity["id"]:
                # Update existing entity
                match_idx = idx
                break

        if match_idx is None:
            workfile_entities.append(workfile_entity)
        else:
            workfile_entities[match_idx] = workfile_entity
