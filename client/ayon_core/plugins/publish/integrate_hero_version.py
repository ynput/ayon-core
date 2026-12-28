"""Integrate hero version of published product."""
from __future__ import annotations

import os
import sys
import copy
import json
import itertools
import shutil
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterable, Optional

import clique
import pyblish.api
import pyblish.logic
import ayon_api
from ayon_api.operations import (
    OperationsSession,
    new_version_entity,
)
from ayon_api.utils import create_entity_id

from ayon_core.lib import source_hash
from ayon_core.lib.file_transaction import (
    FileTransaction,
    DuplicateDestinationError,
)
from ayon_core.pipeline.publish import (
    get_publish_template_name_for_instance,
    get_trait_representations,
    has_trait_representations,
    OptionalPyblishPluginMixin,
    PublishError,
)
from ayon_core.pipeline.traits import (
    Persistent,
    Representation,
    get_transfers_from_representations,
    get_legacy_files_for_representation,
    replace_paths_in_representation,
)

if TYPE_CHECKING:
    from ayon_core.lib import BoolDef
    from ayon_core.pipeline import Anatomy
    from ayon_core.pipeline.anatomy.templates import (
        TemplateItem as AnatomyTemplateItem,
        AnatomyStringTemplate
    )
    from ayon_core.pipeline.create import CreateContext, CreatedInstance


def prepare_changes(
    old_entity: dict[str, Any],
    new_entity: dict[str, Any],
) -> dict[str, Any]:
    """Prepare changes for entity update.

    Args:
        old_entity (dict[str, Any]): Existing entity.
        new_entity (dict[str, Any]): New entity.

    Returns:
        dict[str, Any]: Changes that have new entity.

    """
    changes = {}
    for key in set(new_entity.keys()):
        if key in ("attrib", "data"):
            continue

        if key in new_entity and new_entity[key] != old_entity.get(key):
            changes[key] = new_entity[key]
            continue

    for key in ("attrib", "data"):
        if key not in new_entity:
            continue
        old_values = old_entity.get(key) or {}
        sub_changes = {
            sub_key: value
            for sub_key, value in new_entity[key].items()
            if value != old_values.get(sub_key)
        }
        if sub_changes:
            changes[key] = sub_changes
    return changes


@dataclass
class HeroItem:
    """Instance to integrate a hero version for.

    Args:
        instance (pyblish.api.Instance): Instance to integrate.
        template_key (str): Name of the hero template.
        src_version_entity (dict[str, Any]): Published version entity.
        published_repres (Optional[dict[str, dict[str, Any]]]): Published
            legacy representations info by representation id. Is 'None' for
            an instance using representations with traits.

    """
    instance: pyblish.api.Instance
    template_key: str
    src_version_entity: dict[str, Any]
    published_repres: Optional[dict[str, dict[str, Any]]] = None


class IntegrateHeroVersion(
    OptionalPyblishPluginMixin, pyblish.api.ContextPlugin
):
    """Integrate hero versions of the published versions.

    Instances with representations with traits are integrated using the
    traits workflow, all other instances use the legacy representations.

    Entities of all instances are queried and committed together. If one of
    the instances fails then none of the hero versions is changed.
    """
    label = "Integrate Hero Version"
    # Must happen after IntegrateNew
    order = pyblish.api.IntegratorOrder + 0.1

    settings_category = "core"

    optional = True
    active = True

    # Families are modified using settings
    families = [
        "model",
        "rig",
        "setdress",
        "look",
        "pointcache",
        "animation"
    ]

    # Can specify representation names that will be ignored (lower case)
    ignored_representation_names = []
    db_representation_context_keys = [
        "project",
        "folder",
        "hierarchy",
        "task",
        "product",
        "representation",
        "username",
        "output"
    ]
    # QUESTION/TODO this process should happen on server if crashed due to
    # permissions error on files (files were used or user didn't have perms)
    # *but all other plugins must be successfully completed

    use_hardlinks = False

    @classmethod
    def get_attr_defs_for_context(
        cls, create_context: CreateContext
    ) -> list[BoolDef]:
        # Plugin is optional per instance
        return []

    @classmethod
    def get_attr_defs_for_instance(
        cls, create_context: CreateContext, instance: CreatedInstance
    ) -> list[BoolDef]:
        families = [instance.product_base_type, *instance.families]
        if not pyblish.logic.plugins_by_families([cls], families):
            return []
        return cls.get_attribute_defs()

    def process(self, context: pyblish.api.Context) -> None:
        items = []
        for instance in pyblish.api.instances_by_plugin(context, self):
            if (
                instance.data.get("publish") is False
                or not self.is_active(instance.data)
            ):
                continue

            self.log.debug(
                "Integrating Hero version for product `{}`.".format(
                    instance.data["productName"]
                )
            )
            item = self._prepare_item(instance)
            if item is not None:
                items.append(item)

        if items:
            self._integrate_items(context.data["anatomy"].project_name, items)

    def _prepare_item(
        self, instance: pyblish.api.Instance
    ) -> Optional[HeroItem]:
        """Prepare instance for integration.

        Returns:
            Optional[HeroItem]: Item to integrate or 'None' if hero version
                should not be created for the instance.

        """
        use_traits = has_trait_representations(instance)
        if use_traits:
            # Skip instances that 'IntegrateTraits' did not integrate.
            # NOTE: 'published_representations' is set only by legacy
            #   'IntegrateAsset' so it can't be used to check that.
            if instance.data.get("integrate", True) is False:
                self.log.debug(
                    "*** Instance is marked to skip integrating."
                )
                return None

            if instance.data.get("farm"):
                self.log.debug(
                    "*** Instance is marked to be processed on farm."
                )
                return None

            # 'IntegrateTraits' only integrates persistent representations
            if not any(
                representation.contains_trait(Persistent)
                for representation in get_trait_representations(instance)
            ):
                self.log.debug(
                    "*** Instance has no persistent representations with "
                    "traits."
                )
                return None

            # Don't allow both representations with traits and standard
            #   representations
            if instance.data.get("representations"):
                raise PublishError(
                    f"Instance '{instance.name}' has representations with "
                    "traits but also has standard representations. This is "
                    "not allowed. Please use either representations with "
                    "traits or standard representations, not both."
                )

        elif not instance.data.get("published_representations"):
            self.log.debug(
                "*** There are no published representations on the instance."
            )
            return None

        anatomy = instance.context.data["anatomy"]
        project_name = anatomy.project_name

        template_key = get_publish_template_name_for_instance(
            instance, hero=True, logger=self.log
        )
        hero_template = anatomy.get_template_item(
            "hero", template_key, "path", default=None
        )

        if hero_template is None:
            self.log.warning((
                "!!! Anatomy of project \"{}\" does not have"
                " \"{}\" template key set!"
            ).format(project_name, template_key))
            return None

        self.log.debug("`hero` template check was successful. `{}`".format(
            hero_template
        ))

        published_repres = None
        src_version_entity = instance.data.get("versionEntity")
        if use_traits:
            if src_version_entity is None:
                msg = (
                    f"Instance '{instance.name}' does not have"
                    " 'versionEntity' data. It has to go through the product"
                    " integrator first."
                )
                self.log.error(msg)
                raise PublishError(msg)

        else:
            published_repres = {}
            for repre_id, repre_info in (
                instance.data["published_representations"].items()
            ):
                repre_name = repre_info["representation"]["name"]
                if self._is_ignored_representation(repre_name):
                    self.log.debug(
                        "Filtering representation with name:"
                        f" `{repre_name.lower()}`"
                    )
                    continue
                published_repres[repre_id] = repre_info

            if not published_repres:
                self.log.debug(
                    "*** All published representations were filtered by name."
                )
                return None

            if src_version_entity is None:
                self.log.debug((
                    "Published version entity was not sent in representation"
                    " data. Querying entity from database."
                ))
                src_version_entity = self.version_from_representations(
                    project_name, published_repres
                )

            if not src_version_entity:
                self.log.warning((
                    "!!! Can't find origin version in database."
                    " Skipping hero version publish."
                ))
                return None

        if src_version_entity["version"] == 0:
            self.log.debug("Version 0 cannot have hero version. Skipping.")
            return None

        return HeroItem(
            instance, template_key, src_version_entity, published_repres
        )

    def _integrate_items(
        self, project_name: str, items: list[HeroItem]
    ) -> None:
        """Integrate hero versions of all items with a single commit."""
        hero_versions_by_product_id = {
            version_entity["productId"]: version_entity
            for version_entity in ayon_api.get_hero_versions(
                project_name,
                product_ids={
                    item.src_version_entity["productId"] for item in items
                },
            )
        }
        version_ids = {
            version_entity["id"]
            for version_entity in hero_versions_by_product_id.values()
        }
        # Hero of representations with traits is based on the representations
        #   of the published version
        version_ids.update(
            item.src_version_entity["id"]
            for item in items
            if item.published_repres is None
        )
        repres_by_version_id = defaultdict(list)
        if version_ids:
            for repre_entity in ayon_api.get_representations(
                project_name, version_ids=version_ids
            ):
                repres_by_version_id[repre_entity["versionId"]].append(
                    repre_entity
                )

        op_session = OperationsSession()
        backup_dirs: dict[str, Optional[str]] = {}
        try:
            for item in items:
                hero_publish_dir = self.get_publish_dir(
                    item.instance, item.template_key
                )
                if hero_publish_dir not in backup_dirs:
                    backup_dirs[hero_publish_dir] = (
                        self._backup_hero_version_dir(hero_publish_dir)
                    )

                old_version = hero_versions_by_product_id.get(
                    item.src_version_entity["productId"]
                )
                old_repres = []
                if old_version:
                    old_repres = repres_by_version_id[old_version["id"]]

                new_hero_version = self._prepare_hero_version(
                    item.instance,
                    project_name,
                    op_session,
                    item.src_version_entity,
                    old_version,
                )
                if item.published_repres is None:
                    self.integrate_instance_with_traits(
                        item,
                        project_name,
                        op_session,
                        new_hero_version,
                        old_repres,
                        repres_by_version_id[item.src_version_entity["id"]],
                    )
                else:
                    self.integrate_instance(
                        item,
                        project_name,
                        op_session,
                        new_hero_version,
                        old_repres,
                        hero_publish_dir,
                    )

            op_session.commit()

        except Exception:
            self.log.error((
                "!!! Creating of hero versions failed."
                " Previous hero versions may have lost some data!"
            ))
            self._restore_backup_dirs(backup_dirs)
            raise

        # Remove backups of previous hero versions
        for backup_dir in backup_dirs.values():
            if backup_dir is not None and os.path.exists(backup_dir):
                shutil.rmtree(backup_dir)

    def integrate_instance(
        self,
        item: HeroItem,
        project_name: str,
        op_session: OperationsSession,
        new_hero_version: dict[str, Any],
        old_repres: list[dict[str, Any]],
        hero_publish_dir: str,
    ) -> None:
        """Integrate hero version using legacy representations."""
        instance = item.instance
        published_repres = item.published_repres
        anatomy = instance.context.data["anatomy"]

        all_copied_files = []
        transfers = instance.data.get("transfers", list())
        for _src, dst in transfers:
            dst = os.path.normpath(dst)
            if dst not in all_copied_files:
                all_copied_files.append(dst)

        hardlinks = instance.data.get("hardlinks", list())
        for _src, dst in hardlinks:
            dst = os.path.normpath(dst)
            if dst not in all_copied_files:
                all_copied_files.append(dst)

        all_repre_file_paths = []
        for repre_info in published_repres.values():
            published_files = repre_info.get("published_files") or []
            for file_path in published_files:
                file_path = os.path.normpath(file_path)
                if file_path not in all_repre_file_paths:
                    all_repre_file_paths.append(file_path)

        # TODO this is not best practice of getting resources for publish
        # WARNING due to this we must remove all files from hero publish dir
        instance_publish_dir = os.path.normpath(
            instance.data["publishDir"]
        )
        other_file_paths_mapping = []
        for file_path in all_copied_files:
            # Check if it is from publishDir
            if not file_path.startswith(instance_publish_dir):
                continue

            if file_path in all_repre_file_paths:
                continue

            dst_filepath = file_path.replace(
                instance_publish_dir, hero_publish_dir
            )
            other_file_paths_mapping.append((file_path, dst_filepath))

        old_repres_by_name, inactive_old_repres_by_name = (
            self._split_repres_by_active(old_repres)
        )

        # Separate old representations into `to replace` and `to delete`
        old_repres_to_replace = {}
        old_repres_to_delete = {}
        for repre_info in published_repres.values():
            repre = repre_info["representation"]
            repre_name_low = repre["name"].lower()
            if repre_name_low in old_repres_by_name:
                old_repres_to_replace[repre_name_low] = (
                    old_repres_by_name.pop(repre_name_low)
                )

        if old_repres_by_name:
            old_repres_to_delete = old_repres_by_name

        src_to_dst_file_paths = []
        repre_integrate_data = []
        path_template_obj = anatomy.get_template_item(
            "hero", item.template_key, "path"
        )
        for repre_info in published_repres.values():

            # Skip if new repre does not have published repre files
            published_files = repre_info["published_files"]
            if len(published_files) == 0:
                continue

            # Prepare anatomy data
            anatomy_data = copy.deepcopy(repre_info["anatomy_data"])
            anatomy_data.pop("version", None)

            # Get filled path to repre context
            template_filled = path_template_obj.format_strict(
                anatomy_data
            )
            repre_context = template_filled.used_values
            for key in self.db_representation_context_keys:
                value = anatomy_data.get(key)
                if value is not None:
                    repre_context[key] = value

            # Keep only username
            # NOTE This is to avoid storing all user attributes and data
            #   to representation
            if "user" not in repre_context:
                repre_context["user"] = {
                    "name": anatomy_data["user"]["name"]
                }

            # Prepare new repre
            repre_entity = copy.deepcopy(repre_info["representation"])
            repre_entity.pop("id", None)
            repre_entity["versionId"] = new_hero_version["id"]
            repre_entity["context"] = repre_context
            repre_entity["attrib"] = {
                "path": str(template_filled),
                "template": path_template_obj.template
            }

            dst_paths = []
            is_udim = bool(repre_context.get("udim"))
            # Prepare paths of source and destination files
            if len(published_files) == 1:
                dst_paths.append(str(template_filled))
                src_to_dst_file_paths.append(
                    (published_files[0], template_filled)
                )
            else:
                collections, remainders = clique.assemble(published_files)
                if remainders or not collections or len(collections) > 1:
                    raise Exception((
                        "Integrity error. Files of published"
                        " representation are a combination of frame"
                        " collections and single files. Collections:"
                        " `{}` Single files: `{}`"
                    ).format(str(collections), str(remainders)))

                src_col = collections[0]

                # Get head and tail for collection
                frame_splitter = "_-_FRAME_SPLIT_-_"
                if is_udim:
                    anatomy_data["udim"] = frame_splitter
                else:
                    anatomy_data["frame"] = frame_splitter
                _template_filled = path_template_obj.format_strict(
                    anatomy_data
                )
                head, tail = _template_filled.split(frame_splitter)
                padding = anatomy.templates_obj.frame_padding

                dst_col = clique.Collection(
                    head=head, padding=padding, tail=tail
                )
                dst_col.indexes.clear()
                dst_col.indexes.update(src_col.indexes)
                for src_file, dst_file in zip(src_col, dst_col):
                    src_to_dst_file_paths.append(
                        (src_file, dst_file)
                    )
                    dst_paths.append(dst_file)

            repre_integrate_data.append(
                (repre_entity, dst_paths)
            )

        self._transfer_files(
            itertools.chain(
                src_to_dst_file_paths,
                other_file_paths_mapping
            )
        )

        # Update prepared representation etity data with files
        #   and integrate it to server.
        # NOTE: This must happen with existing files on disk because of
        #   file hash.
        for repre_entity, dst_paths in repre_integrate_data:
            repre_files = self.get_files_info(dst_paths, anatomy)
            repre_entity["files"] = repre_files

            repre_name_low = repre_entity["name"].lower()
            # Replace current representation
            if repre_name_low in old_repres_to_replace:
                old_repre = old_repres_to_replace.pop(repre_name_low)

                repre_entity["id"] = old_repre["id"]
                update_data = prepare_changes(old_repre, repre_entity)

                op_session.update_entity(
                    project_name,
                    "representation",
                    old_repre["id"],
                    update_data
                )

            # Activate representation
            elif repre_name_low in inactive_old_repres_by_name:
                inactive_repre = inactive_old_repres_by_name.pop(
                    repre_name_low
                )
                repre_entity["id"] = inactive_repre["id"]
                update_data = prepare_changes(
                    inactive_repre, repre_entity
                )
                op_session.update_entity(
                    project_name,
                    "representation",
                    inactive_repre["id"],
                    update_data
                )

            # Create representation
            else:
                op_session.create_entity(
                    project_name,
                    "representation",
                    repre_entity
                )

        # Deactivate not replaced representations
        for repre in old_repres_to_delete.values():
            op_session.update_entity(
                project_name,
                "representation",
                repre["id"],
                {"active": False}
            )

        self.log.debug((
            "Hero version integration for product `{}` finished."
        ).format(
            instance.data["productName"]
        ))

    def integrate_instance_with_traits(
        self,
        item: HeroItem,
        project_name: str,
        op_session: OperationsSession,
        new_hero_version: dict[str, Any],
        old_repres: list[dict[str, Any]],
        repre_entities: list[dict[str, Any]],
    ) -> None:
        """Integrate hero version using representations with traits."""
        instance = item.instance
        src_version_entity = item.src_version_entity
        anatomy: Anatomy = instance.context.data["anatomy"]
        hero_template: AnatomyTemplateItem = anatomy.get_template_item(
            "hero", item.template_key)

        self.log.debug(
            f"Found {len(repre_entities)} representations for hero version."
        )

        if not repre_entities:
            msg = (
                f"Version '{src_version_entity['id']}' does not have any "
                "representations. At least one representation with traits "
                "has to be published to create hero version."
            )
            self.log.error(msg)
            raise PublishError(msg)

        # Deactivate old representations that are to be replaced
        old_repres_by_name, _ = self._split_repres_by_active(old_repres)
        for repre in repre_entities:
            old_repre = old_repres_by_name.pop(repre["name"].lower(), None)
            if old_repre is not None:
                op_session.update_representation(
                    project_name=project_name,
                    representation_id=old_repre["id"],
                    active=False
                )

        # prepare new representation entities for hero version
        new_repre_entities = []
        representations: list[Representation] = []
        repre_id_map = {}

        for repre in repre_entities:
            if (
                repre["active"] is False
                or self._is_ignored_representation(repre["name"])
                or not repre["traits"]
            ):
                continue

            representation = Representation.from_dict(
                name=repre["name"],
                representation_id=None,
                trait_data=json.loads(repre["traits"])
            )
            repre_id_map[representation.representation_id] = (
                representation
            )
            representations.append(representation)
            new_repre = copy.deepcopy(repre)
            new_repre["versionId"] = new_hero_version["id"]
            new_repre["id"] = representation.representation_id
            new_repre["traits"] = representation.traits_as_dict()
            new_repre_entities.append(new_repre)

        self.log.debug(
            "Prepared representations for hero version: %s",
            [repre.name for repre in representations]
        )
        self.log.debug(f"Hero template: {hero_template['path']}")

        transfers = get_transfers_from_representations(
            instance,
            template=hero_template,
            representations=representations)

        self.log.debug(f"got {len(transfers)} file transfers to "
                       "process for hero version.")
        self._transfer_files(
            (
                transfer.source.as_posix(),
                transfer.destination.as_posix(),
            )
            for transfer in transfers
        )

        # create new representation entities and prepare legacy file
        #   attrib
        for new_repre in new_repre_entities:
            representation = repre_id_map[new_repre["id"]]
            transfer_items = [
                transfer
                for transfer in transfers
                if getattr(
                    transfer, "representation", None
                ) is representation
            ]
            files = get_legacy_files_for_representation(
                transfer_items=transfer_items,
                representation=representation,
                anatomy=anatomy,
            )
            new_repre["files"] = files

            # replace original paths with the destination
            # in representation entity
            replace_paths_in_representation(new_repre, transfers)

            op_session.create_entity(
                project_name, "representation", new_repre
            )

        self.log.debug(
            "Hero version integration with representations traits for product"
            f" `{instance.data['productName']}` finished."
        )

    def _is_ignored_representation(self, repre_name: str) -> bool:
        return repre_name.lower() in self.ignored_representation_names

    @staticmethod
    def _split_repres_by_active(
        repres: list[dict[str, Any]],
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        """Split representations by active state, keyed by lower name.

        Returns:
            tuple[dict[str, dict], dict[str, dict]]: Active and inactive
                representations by lowered representation name.

        """
        active_repres_by_name = {}
        inactive_repres_by_name = {}
        for repre in repres:
            low_name = repre["name"].lower()
            if repre["active"]:
                active_repres_by_name[low_name] = repre
            else:
                inactive_repres_by_name[low_name] = repre
        return active_repres_by_name, inactive_repres_by_name

    def _prepare_hero_version(
        self,
        instance: pyblish.api.Instance,
        project_name: str,
        op_session: OperationsSession,
        src_version_entity: dict[str, Any],
        old_version: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        """Prepare hero version entity and add create/update operation.

        The hero version entity is also stored to
        `instance.data["heroVersionEntity"]`.

        Returns:
            dict[str, Any]: New hero version entity.

        """
        entity_id = old_version["id"] if old_version else None

        tags = instance.data.get("versionTags")
        if tags is not None:
            # Tags contents are checked at earlier step "IntegrateAsset"
            # Force the type to be list for the new_version_entity call.
            tags = list(tags)

        new_hero_version = new_version_entity(
            - src_version_entity["version"],
            src_version_entity["productId"],
            task_id=src_version_entity.get("taskId"),
            data=copy.deepcopy(src_version_entity["data"]),
            attribs=copy.deepcopy(src_version_entity["attrib"]),
            entity_id=entity_id,
            tags=tags,
        )

        if old_version:
            self.log.debug("Replacing old hero version.")
            update_data = prepare_changes(
                old_version, new_hero_version
            )
            op_session.update_entity(
                project_name,
                "version",
                old_version["id"],
                update_data
            )
        else:
            self.log.debug("Creating first hero version.")
            op_session.create_entity(
                project_name, "version", new_hero_version
            )

        # Store hero entity to 'instance.data'
        instance.data["heroVersionEntity"] = new_hero_version
        return new_hero_version

    def _restore_backup_dirs(
        self, backup_dirs: dict[str, Optional[str]]
    ) -> None:
        """Restore hero publish directories from their backups.

        Directories without a backup did not exist before, so they are
        removed.

        Args:
            backup_dirs (dict[str, Optional[str]]): Backup directory by hero
                publish directory. Is 'None' if there was nothing to backup.

        """
        for hero_publish_dir, backup_dir in backup_dirs.items():
            if backup_dir is not None and not os.path.exists(backup_dir):
                continue

            # Failed directory should not stop the others from being restored
            try:
                if os.path.exists(hero_publish_dir):
                    shutil.rmtree(hero_publish_dir)
                if backup_dir is not None:
                    os.rename(backup_dir, hero_publish_dir)
            except OSError:
                self.log.error(
                    f'Failed to restore "{hero_publish_dir}"'
                    f' from backup "{backup_dir}"',
                    exc_info=True,
                )

    def _backup_hero_version_dir(
        self, hero_publish_dir: str
    ) -> Optional[str]:
        """Move current hero version publish directory to backup location.

        Args:
            hero_publish_dir (str): The path to current hero
                version publish directory.

        Returns:
            Optional[str]: The path to backup directory or 'None' if hero
                version publish directory does not exist yet.

        """
        if not os.path.exists(hero_publish_dir):
            return None

        backup_hero_publish_dir = f"{hero_publish_dir}.BACKUP"
        # max backup dirs present
        max_idx = 10
        idx = 0
        _backup_hero_publish_dir = backup_hero_publish_dir
        while os.path.exists(_backup_hero_publish_dir):
            self.log.debug(
                "Backup folder already exists. "
                f'Trying to remove "{_backup_hero_publish_dir}"'
            )

            try:
                shutil.rmtree(_backup_hero_publish_dir)
                backup_hero_publish_dir = _backup_hero_publish_dir
                break
            except Exception:
                self.log.info(
                    "Could not remove previous backup folder. "
                    "Trying to add index to folder name."
                )

            _backup_hero_publish_dir = (
                backup_hero_publish_dir + str(idx)
            )
            if not os.path.exists(_backup_hero_publish_dir):
                backup_hero_publish_dir = _backup_hero_publish_dir
                break

            if idx > max_idx:
                raise AssertionError(
                    "Backup folders are fully occupied "
                    f'to max index "{max_idx}"'
                )
            idx += 1

        self.log.debug(f'Backup folder path is "{backup_hero_publish_dir}"')
        try:
            os.rename(hero_publish_dir, backup_hero_publish_dir)
        except PermissionError as exc:
            raise AssertionError(
                "Could not create hero version because it is not "
                "possible to replace current hero files."
            ) from exc

        return backup_hero_publish_dir

    def _transfer_files(
        self, src_dst_pairs: Iterable[tuple[str, str]]
    ) -> None:
        """Copy (or hardlink) files to their hero destinations.

        Transfers are rolled back if any of them fails.

        Args:
            src_dst_pairs (Iterable[tuple[str, str]]): Source and
                destination paths.

        """
        file_transactions = FileTransaction(
            log=self.log,
            # Enforce unique transfers
            allow_queue_replacements=False
        )
        mode = FileTransaction.MODE_COPY
        if self.use_hardlinks:
            mode = FileTransaction.MODE_HARDLINK

        try:
            for src_path, dst_path in src_dst_pairs:
                file_transactions.add(src_path, dst_path, mode=mode)

            self.log.debug("Integrating source files to destination ...")
            file_transactions.process()

        except DuplicateDestinationError as exc:
            # Raise DuplicateDestinationError as PublishError
            # and rollback the transactions
            file_transactions.rollback()
            raise PublishError(str(exc)).with_traceback(sys.exc_info()[2])

        except Exception as exc:
            # Rollback the transactions
            file_transactions.rollback()
            self.log.critical("Error when copying files", exc_info=True)
            raise exc

        # Finalizing can't rollback safely so no use for moving it to
        # the try, except.
        file_transactions.finalize()

    def get_files_info(
        self, filepaths: Iterable[str], anatomy: Anatomy
    ) -> list[dict[str, Any]]:
        """Prepare 'files' info portion for representations.

        Arguments:
            filepaths (Iterable[str]): List of transferred file paths.
            anatomy (Anatomy): Project anatomy.

        Returns:
            list[dict[str, Any]]: Representation 'files' information.

        """
        file_infos = []
        for filepath in filepaths:
            file_info = self.prepare_file_info(filepath, anatomy)
            file_infos.append(file_info)
        return file_infos

    def prepare_file_info(
        self, path: str, anatomy: Anatomy
    ) -> dict[str, Any]:
        """ Prepare information for one file (asset or resource)

        Arguments:
            path (str): Destination url of published file.
            anatomy (Anatomy): Project anatomy part from instance.

        Returns:
            dict[str, Any]: Representation file info dictionary.

        """
        return {
            "id": create_entity_id(),
            "name": os.path.basename(path),
            "path": self.get_rootless_path(anatomy, path),
            "size": os.path.getsize(path),
            "hash": source_hash(path),
            "hash_type": "op3",
        }

    def get_publish_dir(
        self,
        instance: pyblish.api.Instance,
        template_key: str,
    ) -> str:
        """Get publish directory for hero version.

        Args:
            instance (pyblish.api.Instance): The instance to get data from.
            template_key (str): The template key to use for hero template.

        Returns:
            str: The path to publish directory for hero version.

        """
        anatomy = instance.context.data["anatomy"]
        template_data = copy.deepcopy(instance.data["anatomyData"])

        if "originalBasename" in instance.data:
            template_data.update({
                "originalBasename": instance.data.get("originalBasename")
            })

        template_obj: AnatomyStringTemplate = anatomy.get_template_item(
            "hero", template_key, "directory"
        )
        publish_folder = os.path.normpath(
            template_obj.format_strict(template_data)
        )

        self.log.debug(f'hero publish dir: "{publish_folder}"')

        return publish_folder

    def get_rootless_path(self, anatomy: Anatomy, path: str) -> str:
        """Returns, if possible, path without absolute portion from root
            (eg. 'c:\' or '/opt/..')

         This information is platform dependent and shouldn't be captured.
         Example:
             'c:/projects/MyProject1/Assets/publish...' >
             '{root}/MyProject1/Assets...'

        Args:
            anatomy (Anatomy): Project anatomy.
            path (str): Absolute path.

        Returns:
            str: Path where root path is replaced by formatting string.

        """
        success, rootless_path = anatomy.find_root_template_from_path(path)
        if success:
            path = rootless_path
        else:
            self.log.warning((
                "Could not find root path for remapping \"{}\"."
                " This may cause issues on farm."
            ).format(path))
        return path

    @staticmethod
    def version_from_representations(
        project_name: str,
        published_repres: dict[str, dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        """Get source version entity from published representations.

        Args:
            project_name (str): The name of the project.
            published_repres (dict[str, dict[str, Any]]): Published
                representations info by representation id, as stored in
                `instance.data["published_representations"]`.

        Returns:
            Optional[dict[str, Any]]: The version entity if found,
                otherwise None.

        """
        for repre_info in published_repres.values():
            version = ayon_api.get_version_by_id(
                project_name, repre_info["representation"]["versionId"]
            )
            if version:
                return version
        return None
