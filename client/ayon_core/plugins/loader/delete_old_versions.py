from __future__ import annotations

import os
import collections
import json
import shutil
from typing import Optional, Any

import ayon_api
from ayon_api.operations import OperationsSession

from ayon_core.lib import (
    format_file_size,
    AbstractAttrDef,
    NumberDef,
    BoolDef,
    TextDef,
    UILabelDef,
)
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.pipeline import Anatomy
from ayon_core.pipeline.actions import (
    ActionForm,
    LoaderActionItem,
    LoaderActionPlugin,
    LoaderActionResult,
    LoaderActionSelection,
)


class DeleteOldVersions(LoaderActionPlugin):
    """Deletes specific number of old version"""

    is_multiple_contexts_compatible = True
    sequence_splitter = "__sequence_splitter__"

    requires_confirmation = True

    def get_action_items(
        self, selection: LoaderActionSelection
    ) -> list[LoaderActionItem]:
        # Do not show in hosts
        if self.host_name is not None:
            return []

        settings = selection.get_project_settings()
        actions_settings = settings["core"]["tools"]["loader"].get(
            "actions", {})

        if not any(
            actions_settings.setdefault(key, True)
            for key in (
                "delete_old_versions",
                "delete_selected_versions",
                "calculate_versions_size",
            )
        ):
            return []

        versions = selection.get_selected_version_entities()
        if not versions:
            return []

        product_ids = {
            version["productId"]
            for version in versions
        }

        output = []
        if actions_settings["delete_old_versions"]:
            output.append(LoaderActionItem(
                group_label="Delete Versions",
                label="Old versions",
                order=35,
                data={
                    "product_ids": list(product_ids),
                    "action": "delete-versions",
                },
                icon=MaterialSymbolsIcon("delete", color="#d8d8d8"),
            ))

        if actions_settings["delete_selected_versions"]:
            output.append(LoaderActionItem(
                group_label="Delete Versions",
                label="Selected versions",
                order=35,
                data={
                    "version_ids": [version["id"] for version in versions],
                    "action": "delete-selected-version",
                },
                icon=MaterialSymbolsIcon("delete_sweep", color="#d8d8d8"),
            ))

        if actions_settings["calculate_versions_size"]:
            output.append(LoaderActionItem(
                label="Calculate Versions size",
                order=34,
                data={
                    "product_ids": list(product_ids),
                    "action": "calculate-versions-size",
                },
                icon=MaterialSymbolsIcon("auto_delete", color="#d8d8d8"),
            ))
        return output

    def execute_action(
        self,
        selection: LoaderActionSelection,
        data: dict[str, Any],
        form_values: dict[str, Any],
    ) -> Optional[LoaderActionResult]:
        step = form_values.get("step")
        action = data["action"]
        versions_to_keep = form_values.get("versions_to_keep")
        remove_publish_folder = form_values.get("remove_publish_folder")
        if step is None:
            if action == "delete-selected-version":
                return self._first_selected_versions_step(
                    remove_publish_folder,
                )
            return self._first_step(
                action,
                versions_to_keep,
                remove_publish_folder,
            )

        if versions_to_keep is None:
            versions_to_keep = 2
        if remove_publish_folder is None:
            remove_publish_folder = False

        if step == "prepare-selected-data":
            return self._prepare_selected_data_step(
                remove_publish_folder,
                selection,
            )

        if step == "prepare-data":
            product_ids = data["product_ids"]
            return self._prepare_data_step(
                action,
                versions_to_keep,
                remove_publish_folder,
                product_ids,
                selection,
            )

        if step == "delete-versions":
            return self._delete_versions_step(
                selection.project_name, form_values, selection
            )
        return None

    def _first_selected_versions_step(
        self,
        remove_publish_folder: Optional[bool],
    ) -> LoaderActionResult:
        if remove_publish_folder is None:
            remove_publish_folder = False

        return LoaderActionResult(
            form=ActionForm(
                title="Delete Selected Versions",
                fields=[
                    TextDef("step", visible=False),
                    BoolDef(
                        "remove_publish_folder",
                        label="Remove publish folder",
                        default=False,
                    ),
                ],
            ),
            form_values={
                "step": "prepare-selected-data",
                "remove_publish_folder": remove_publish_folder,
            },
        )

    def _first_step(
        self,
        action: str,
        versions_to_keep: Optional[int],
        remove_publish_folder: Optional[bool],
    ) -> LoaderActionResult:
        fields: list[AbstractAttrDef] = [
            TextDef(
                "step",
                visible=False,
            ),
            NumberDef(
                "versions_to_keep",
                label="Versions to keep",
                minimum=0,
                default=2,
            ),
        ]
        if action == "delete-versions":
            fields.append(
                BoolDef(
                    "remove_publish_folder",
                    label="Remove publish folder",
                    default=False,
                )
            )

        form_values = {
            key: value
            for key, value in (
                ("remove_publish_folder", remove_publish_folder),
                ("versions_to_keep", versions_to_keep),
            )
            if value is not None
        }
        form_values["step"] = "prepare-data"
        return LoaderActionResult(
            form=ActionForm(
                title="Delete Old Versions",
                fields=fields,
            ),
            form_values=form_values
        )

    def _prepare_data_step(
        self,
        action: str,
        versions_to_keep: int,
        remove_publish_folder: bool,
        entity_ids: set[str],
        selection: LoaderActionSelection,
    ):
        versions_by_product_id = collections.defaultdict(list)
        for version in selection.entities.get_products_versions(entity_ids):
            # Keep hero version
            if versions_to_keep != 0 and version["version"] < 0:
                continue
            versions_by_product_id[version["productId"]].append(version)

        versions_to_delete = []
        for product_id, versions in versions_by_product_id.items():
            if versions_to_keep == 0:
                versions_to_delete.extend(versions)
                continue

            if len(versions) <= versions_to_keep:
                continue

            versions.sort(key=lambda v: v["version"])
            for _ in range(versions_to_keep):
                if not versions:
                    break
                versions.pop(-1)
            versions_to_delete.extend(versions)

        self.log.debug(
            f"Collected versions to delete ({len(versions_to_delete)})"
        )

        version_ids = {
            version["id"]
            for version in versions_to_delete
        }
        if not version_ids:
            return LoaderActionResult(
                message="Skipping. Nothing to delete.",
                success=False,
            )

        size, _, _ = self._get_representations_data(
            selection, version_ids
        )

        if action == "calculate-versions-size":
            return LoaderActionResult(
                message="Calculated size",
                success=True,
                form=ActionForm(
                    title="Calculated versions size",
                    fields=[
                        UILabelDef(
                            f"Total size of files: {format_file_size(size)}"
                        ),
                    ],
                    submit_label=None,
                    cancel_label="Close",
                ),
            )

        form, form_values = self._get_delete_form(
            size,
            remove_publish_folder,
            list(version_ids),
        )
        return LoaderActionResult(
            form=form,
            form_values=form_values
        )

    def _prepare_selected_data_step(
        self,
        remove_publish_folder: bool,
        selection: LoaderActionSelection,
    ) -> LoaderActionResult:
        version_ids = selection.selected_ids
        if not version_ids:
            return LoaderActionResult(
                message="No versions selected.",
                success=False,
            )

        selected_versions = selection.get_selected_version_entities()
        hero_versions = [
            version for version in selected_versions
            if version["version"] < 0
        ]
        if hero_versions:
            return LoaderActionResult(
                message="Hero versions cannot be deleted.",
                success=False,
            )

        size, _, _ = self._get_representations_data(
            selection, version_ids
        )
        form, form_values = self._get_delete_form(
            size,
            remove_publish_folder,
            list(version_ids)
        )
        return LoaderActionResult(form=form, form_values=form_values)

    def _get_representations_data(
        self,
        selection: LoaderActionSelection,
        version_ids: set[str],
    ) -> tuple[int, dict[str, list[str]], dict[str, list[str]]]:
        project = selection.entities.get_project()
        anatomy = Anatomy(project["name"], project_entity=project)
        repres = selection.entities.get_versions_representations(version_ids)

        self.log.debug(
            f"Collected representations to remove ({len(repres)})"
        )
        filepaths_by_repre_id = {}
        repre_ids_by_version_id = {
            version_id: [] for version_id in version_ids
        }
        for repre in repres:
            repre_ids_by_version_id[repre["versionId"]].append(repre["id"])
            filepaths_by_repre_id[repre["id"]] = [
                anatomy.fill_root(repre_file["path"])
                for repre_file in repre["files"]
            ]

        size = sum(
            os.path.getsize(filepath)
            for filepaths in filepaths_by_repre_id.values()
            for filepath in filepaths
            if os.path.exists(filepath)
        )
        return size, repre_ids_by_version_id, filepaths_by_repre_id

    def _delete_versions_step(
        self,
        project_name: str,
        form_values: dict[str, Any],
        selection: LoaderActionSelection,
    ) -> LoaderActionResult:
        version_ids = json.loads(form_values["version_ids"])
        remove_publish_folder = form_values["remove_publish_folder"]
        if form_values["delete_value"].lower() != "delete":
            size, _, _ = self._get_representations_data(
                selection, set(version_ids)
            )
            form, form_values = self._get_delete_form(
                size,
                remove_publish_folder,
                version_ids,
                True,
            )
            return LoaderActionResult(
                form=form,
                form_values=form_values,
            )

        _, repre_ids_by_version_id, filepaths_by_repre_id = (
            self._get_representations_data(selection, set(version_ids))
        )
        candidate_product_ids = self._get_candidate_products_to_delete(
            selection, version_ids
        )

        op_session = OperationsSession()
        total_versions = len(version_ids)
        removed_by_path: dict[str, bool] = {}
        kept_version_ids = []
        try:
            for version_idx, version_id in enumerate(version_ids):
                self.log.info(
                    f"Progressing version {version_idx + 1}/{total_versions}"
                )
                version_removed = True
                for repre_id in repre_ids_by_version_id[version_id]:
                    repre_removed = True
                    for filepath in filepaths_by_repre_id[repre_id]:
                        if remove_publish_folder:
                            filepath = os.path.dirname(filepath)
                        if filepath not in removed_by_path:
                            removed_by_path[filepath] = self._remove_path(
                                filepath
                            )
                        if not removed_by_path[filepath]:
                            repre_removed = False

                    if repre_removed:
                        op_session.delete_entity(
                            project_name, "representation", repre_id
                        )
                    else:
                        version_removed = False

                if version_removed:
                    op_session.delete_entity(
                        project_name, "version", version_id
                    )
                else:
                    kept_version_ids.append(version_id)
            self.log.info("All done")

        except Exception:
            self.log.error("Failed to delete versions.", exc_info=True)
            return LoaderActionResult(
                message="Failed to delete versions.",
                success=False,
            )

        finally:
            op_session.commit()

        if candidate_product_ids:
            self._delete_empty_products(
                project_name, candidate_product_ids
            )

        if kept_version_ids:
            labels = self._get_version_labels(selection, kept_version_ids)
            self.log.warning(
                "Kept versions because some of their files could not be"
                f" removed: {', '.join(labels)}"
            )
            return LoaderActionResult(
                message=(
                    f"Could not remove files of {len(kept_version_ids)}"
                    " version(s), so they were not deleted: "
                    f"{', '.join(labels)}. Their files may be removed"
                    " partially. Fix the cause and run the action again."
                ),
                success=False,
            )

        return LoaderActionResult(
            message="Deleted versions",
            success=True,
        )

    def _remove_path(self, path: str) -> bool:
        """Remove file or folder, return whether it is gone."""
        try:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            self.log.warning(f"Failed to remove {path}", exc_info=True)
            return False

        if os.path.exists(path):
            self.log.warning(f"Failed to remove {path}")
            return False
        return True

    def _get_version_labels(
        self,
        selection: LoaderActionSelection,
        version_ids: list[str],
    ) -> list[str]:
        versions = selection.entities.get_versions(set(version_ids))
        products_by_id = {
            product["id"]: product
            for product in selection.entities.get_products(
                {version["productId"] for version in versions}
            )
        }
        return [
            f"{products_by_id[version['productId']]['name']}"
            f" v{version['version']:03d}"
            for version in versions
        ]

    def _get_candidate_products_to_delete(
        self,
        selection: LoaderActionSelection,
        version_ids: list[str],
    ) -> set[str]:
        """Get ids of products that would be left without any version.

        This is only a preliminary check based on the selection's cached
        entities, run before any deletes are committed. The result is
        used to narrow down which products need to be re-checked against
        the server after the version deletes are committed, see
        '_delete_empty_products'.

        """
        # Note that technically this excludes inactive versions in the response
        # which is ok, because we will do a post version delete more
        # conservative check on the product to see if it has *any* versions
        # left, including inactive ones.
        deleted_version_ids = set(version_ids)
        product_ids = {
            version["productId"]
            for version in selection.entities.get_versions(
                deleted_version_ids
            )
        }
        version_ids_by_product_id = collections.defaultdict(set)
        for version in selection.entities.get_products_versions(
            product_ids
        ):
            version_ids_by_product_id[version["productId"]].add(
                version["id"]
            )

        return {
            product_id
            for product_id, product_version_ids in (
                version_ids_by_product_id.items()
            )
            if product_version_ids <= deleted_version_ids
        }

    def _delete_empty_products(
        self,
        project_name: str,
        candidate_product_ids: set[str],
    ) -> None:
        """Delete products that have no versions left.

        Runs as its own operation session, after the version deletes are
        already committed, and re-queries the server directly (bypassing
        the selection's entity cache) to confirm which of the candidate
        products still have no versions. This keeps the window in which
        a concurrently published version could be deleted along with its
        product as small as possible.

        """
        product_ids_with_versions = {
            version["productId"]
            for version in ayon_api.get_versions(
                project_name,
                product_ids=candidate_product_ids,
                fields={"id", "productId"},
                latest=True,
                active=None,  # include both active and inactive versions
            )
        }
        empty_product_ids = (
            candidate_product_ids - product_ids_with_versions
        )
        if not empty_product_ids:
            return

        op_session = OperationsSession()
        for product_id in empty_product_ids:
            self.log.info(
                f"Deleting product {product_id} without versions left"
            )
            op_session.delete_entity(
                project_name, "product", product_id
            )
        op_session.commit()

    def _get_delete_form(
        self,
        size: int,
        remove_publish_folder: bool,
        version_ids: list[str],
        repeated: bool = False,
    ) -> tuple[ActionForm, dict[str, Any]]:
        versions_len = len(version_ids)
        fields = [
            UILabelDef(
                f"Going to delete {versions_len} versions<br/>"
                f"- total size of files: {format_file_size(size)}<br/>"
            ),
            UILabelDef("Are you sure you want to continue?"),
            TextDef(
                "delete_value",
                placeholder="Type 'delete' to confirm...",
            ),
        ]
        if repeated:
            fields.append(UILabelDef(
                "*Please fill in '**delete**' to confirm deletion.*"
            ))
        fields.extend([
            TextDef(
                "version_ids",
                visible=False,
            ),
            TextDef(
                "step",
                visible=False,
            ),
            BoolDef(
                "remove_publish_folder",
                label="Remove publish folder",
                default=False,
                visible=False,
            )
        ])

        form = ActionForm(
            title="Delete versions",
            submit_label="Delete",
            cancel_label="Close",
            fields=fields,
        )
        form_values = {
            "version_ids": json.dumps(version_ids),
            "step": "delete-versions",
            "remove_publish_folder": remove_publish_folder,
        }
        return form, form_values
