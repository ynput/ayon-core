from __future__ import annotations

import os
import re
import sys
import copy
from collections import defaultdict
from typing import Iterable, Any

import pyblish.api
from ayon_api import (
    get_attributes_for_type,
    get_products,
    get_versions,
    get_representations,
)
from ayon_api.operations import (
    OperationsSession,
    new_product_entity,
    new_version_entity,
    new_representation_entity,
)
from ayon_api.utils import create_entity_id

from ayon_core.lib import source_hash, Logger
from ayon_core.lib.file_transaction import (
    FileTransaction,
    DuplicateDestinationError
)
from ayon_core.pipeline.publish import (
    PublishError,
    get_publish_template_name_for_instance,
)
from ayon_core.pipeline.publish.lib import get_file_collections
from ayon_core.pipeline import is_product_base_type_supported
from ayon_core.pipeline.anatomy import (
    Anatomy,
    AnatomyStringTemplate,
    AnatomyTemplateResult,
    AnatomyRoot,
)

log = Logger.get_logger(__name__)

PublishRepresentation = dict[str, Any]


# NOTE: These are intentionally not dataclasses. Pyblish plugin discovery
#   can fail on dataclasses in plugin files, see:
#   https://github.com/ynput/ayon-core/pull/2050
class _PreparedRepresentation:
    def __init__(
        self,
        representation: dict[str, Any],
        repre_update_data: dict[str, Any] | None,
        anatomy_data: dict[str, Any],
        transfers: list[tuple[str, str]],
        published_files: list[str],
        rootless_by_dst: dict[str, str],
    ) -> None:
        self.representation = representation
        self.repre_update_data = repre_update_data
        self.anatomy_data = anatomy_data
        self.transfers = transfers
        self.published_files = published_files
        # Rootless path for each transfer destination, resolved from the
        #   root used to fill the publish template.
        self.rootless_by_dst = rootless_by_dst

    def to_dict(self) -> dict[str, Any]:
        return {
            "representation": self.representation,
            "repre_update_data": self.repre_update_data,
            "anatomy_data": self.anatomy_data,
            "transfers": self.transfers,
            "published_files": self.published_files,
        }


class _PreparedInstance:
    def __init__(
        self,
        instance: pyblish.api.Instance,
        prepared_representations: list[_PreparedRepresentation],
        operations: OperationsSession,
        existing_repres_by_name: dict[str, dict[str, Any]],
        resource_destinations: set[str],
        anatomy: Anatomy,
        preferred_root_name: str | None,
    ) -> None:
        self.instance = instance
        self.prepared_representations = prepared_representations
        self.operations = operations
        self.existing_repres_by_name = existing_repres_by_name
        self.resource_destinations = resource_destinations
        self.anatomy = anatomy
        # Only used for instance resource files ('transfers' and
        #   'hardlinks'), representation files know their root already.
        self.preferred_root_name = preferred_root_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance": self.instance,
            "prepared_representations": [
                representation.to_dict()
                for representation in self.prepared_representations
            ],
            "existing_repres_by_name": self.existing_repres_by_name,
            "resource_destinations": self.resource_destinations,
            "anatomy": self.anatomy,
            "preferred_root_name": self.preferred_root_name,
        }


def prepare_changes(
    old_entity: dict[str, Any],
    new_entity: dict[str, Any],
) -> dict[str, Any]:
    """Prepare changes for entity update.

    Args:
        old_entity: Existing entity.
        new_entity: New entity.

    Returns:
        dict[str, Any]: Changes that have new entity.

    """
    changes = {}
    for key in set(new_entity.keys()):
        if key == "attrib":
            continue

        if key in new_entity and new_entity[key] != old_entity.get(key):
            changes[key] = new_entity[key]
            continue

    attrib_changes = {}
    if "attrib" in new_entity:
        for key, value in new_entity["attrib"].items():
            if value != old_entity["attrib"].get(key):
                attrib_changes[key] = value
    if attrib_changes:
        changes["attrib"] = attrib_changes
    return changes


def get_instance_families(
    instance: pyblish.api.Instance,
) -> list[Any]:
    """Get all families of the instance"""
    # todo: move this to lib?
    family = instance.data.get("family")
    families = []
    if family:
        families.append(family)

    for _family in (instance.data.get("families") or []):
        if _family not in families:
            families.append(_family)

    return families


def get_frame_padded(frame: int, padding: int) -> str:
    """Return frame number as string with `padding` amount of padded zeros"""
    return "{frame:0{padding}d}".format(padding=padding, frame=frame)


def get_colorspace_template_value(
    colorspace_data: dict[str, Any] | None,
) -> str | None:
    """Get the `colorspace` template value from representation data.

    Only a real colorspace name is used. Display and view are not a
    colorspace, so they are never turned into one.

    Args:
        colorspace_data (dict[str, Any] | None): Representation
            `colorspaceData`.

    Returns:
        str | None: Colorspace name with spaces replaced by
            underscores, or None when there is no colorspace.

    """
    if not colorspace_data:
        return None
    colorspace = colorspace_data.get("colorspace")
    if not colorspace:
        return None
    # replace spaces with underscores
    # pipeline.colorspace.parse_colorspace_from_filepath
    # is checking it with underscores too
    return colorspace.replace(" ", "_")


class IntegrateAsset(pyblish.api.ContextPlugin):
    """Register publish in the database and transfer files to destinations.

    Steps:
        1) Register the product and version
        2) Transfer the representation files to the destination
        3) Register the representation

    Requires:
        instance.data['representations'] - must be a list and each member
        must be a dictionary with following data:
            'files': list of filenames for sequence, string for single file.
                     Only the filename is allowed, without the folder path.
            'stagingDir': "path/to/folder/with/files"
            'name': representation name (usually the same as extension)
            'ext': file extension
        optional data
            "frameStart"
            "frameEnd"
            'fps'
            "data": additional metadata for each representation.

    Optional:
        instance.data['representationIds'] - representation id by
            representation name, so an extractor can write the final id into
            the file it produces. It replaces an existing same-name
            representation that has another id.
    """

    label = "Integrate Products"
    order = pyblish.api.IntegratorOrder

    default_template_name = "publish"
    # Commit operations after this many operations to avoid memory issues or
    # massive payload to the server in one go.
    operations_chunk_size: int = 1000

    # Representation context keys that should always be written to
    # the database even if not used by the destination template
    db_representation_context_keys = [
        "project",
        "hierarchy",
        "folder",
        "task",
        "product",
        "version",
        "representation",
        "username",
        "output",
    ]

    def process(self, context: pyblish.api.Context) -> None:
        instances = []
        for instance in context:
            if (
                instance.data.get("farm")
                or not instance.data.get("publish", True)
                or not instance.data.get("integrate", True)
            ):
                continue

            filtered_repres = self.filter_representations(instance)
            if not filtered_repres:
                product_base_type = instance.data.get("productBaseType")
                if not product_base_type:
                    product_base_type = instance.data["productType"]
                self.log.info(
                    "Skipping, there are no representations"
                    f" to integrate for instance {product_base_type}"
                )
                continue
            instances.append((instance, filtered_repres))

        if not instances:
            return

        file_transactions = FileTransaction(
            log=self.log,
            allow_queue_replacements=False,
        )
        try:
            prepared_instances = self._prepare_instances(
                context, instances, file_transactions
            )
            self._commit_instance_operations(prepared_instances)
            self.log.debug("Integrating source files to destination ...")
            file_transactions.process()
            self._prepare_representation_operations(
                context, prepared_instances
            )
            self._commit_instance_operations(prepared_instances)
        except DuplicateDestinationError as exc:
            file_transactions.rollback()
            raise PublishError(str(exc)).with_traceback(sys.exc_info()[2])
        except Exception as exc:
            file_transactions.rollback()
            self.log.critical("Error when registering", exc_info=True)
            raise exc

        file_transactions.finalize()

    def _commit_instance_operations(
        self, prepared_instances: list[_PreparedInstance]
    ) -> None:
        """Commit all operations sessions in chunks to avoid payload size
        issues. However, enforce that all operations of a single instance are
        committed together to avoid partial commits.
        """
        combined = OperationsSession()
        for prepared_instance in prepared_instances:
            operations = prepared_instance.operations
            if not len(operations):
                continue

            # If the single instance has more operations than the chunk
            # size, commit it directly
            if len(operations) > self.operations_chunk_size:
                operations.commit()
                continue

            # If the combined session is too large, commit existing stack of
            # operations before adding new operations
            if (
                len(combined) + len(operations) > self.operations_chunk_size
            ):
                combined.commit()

            combined.extend(operations._operations)
            operations.clear()
        combined.commit()

    def _prepare_instances(
        self,
        context: pyblish.api.Context,
        instances: list[tuple[
            pyblish.api.Instance, list[PublishRepresentation]
        ]],
        file_transactions: FileTransaction,
    ) -> list[_PreparedInstance]:
        project_name = context.data["projectName"]
        names_by_folder_ids: dict[str, set[str]] = {}
        for instance, _ in instances:
            folder_id = instance.data["folderEntity"]["id"]
            names_by_folder_ids.setdefault(folder_id, set()).add(
                instance.data["productName"]
            )

        products = list(get_products(
            project_name, names_by_folder_ids=names_by_folder_ids
        ))
        products_by_key = {
            (product["folderId"], product["name"]): product
            for product in products
        }

        # Keep track of operations per instance, so if we need to chunk the
        # OperationsSession we can ensure to still commit all operations for a
        # single instance together
        operations_by_instance_id: dict[str, OperationsSession] = {
            instance.id: OperationsSession()
            for instance, _ in instances
        }
        product_entities = {}
        product_operations: dict[tuple[str, str], OperationsSession] = {}
        for instance, _ in instances:
            key = (
                instance.data["folderEntity"]["id"],
                instance.data["productName"],
            )
            if key not in product_entities:
                operations = operations_by_instance_id[instance.id]
                product_entities[key] = self.prepare_product(
                    instance,
                    operations,
                    project_name,
                    existing_product_entity=products_by_key.get(key),
                )
                product_operations[key] = operations

        product_ids = {product["id"] for product in products}
        version_numbers = {
            instance.data["version"] for instance, _ in instances
        }
        versions = []
        if product_ids:
            versions = list(get_versions(
                project_name,
                product_ids=product_ids,
                versions=version_numbers,
            ))
        versions_by_key = {
            (version["productId"], version["version"]): version
            for version in versions
        }

        version_entities = {}
        for instance, _ in instances:
            product_key = (
                instance.data["folderEntity"]["id"],
                instance.data["productName"],
            )
            product_entity = product_entities[product_key]
            version_key = (product_entity["id"], instance.data["version"])
            if version_key not in version_entities:
                operations = product_operations[product_key]
                version_entities[version_key] = self.prepare_version(
                    instance,
                    operations,
                    product_entity,
                    project_name,
                    existing_version=versions_by_key.get(version_key),
                )

        existing_version_ids = {version["id"] for version in versions}
        representations = []
        if existing_version_ids:
            representations = list(get_representations(
                project_name, version_ids=existing_version_ids
            ))
        repres_by_version: dict[
            str, dict[str, dict[str, Any]]
        ] = defaultdict(dict)
        for repre in representations:
            version_id = repre["versionId"]
            repre_name = repre["name"].lower()
            repres_by_version[version_id][repre_name] = repre

        prepared_instances = []
        for instance, filtered_repres in instances:
            product_key = (
                instance.data["folderEntity"]["id"],
                instance.data["productName"],
            )
            product_entity = product_entities[product_key]
            version_key = (product_entity["id"], instance.data["version"])
            version_entity = version_entities[version_key]
            instance.data["versionEntity"] = version_entity
            prepared_instances.append(self._prepare_instance(
                instance,
                filtered_repres,
                file_transactions,
                repres_by_version.get(version_entity["id"], {}),
                operations_by_instance_id[instance.id],
            ))
        return prepared_instances

    def _prepare_instance(
        self,
        instance: pyblish.api.Instance,
        filtered_repres: list[PublishRepresentation],
        file_transactions: FileTransaction,
        existing_repres_by_name: dict[str, dict[str, Any]],
        operations: OperationsSession,
    ) -> _PreparedInstance:
        instance_stagingdir = instance.data.get("stagingDir")
        template_name = self.get_template_name(instance)
        anatomy = instance.context.data["anatomy"]
        publish_template = anatomy.get_template_item("publish", template_name)
        path_template_obj: AnatomyStringTemplate = publish_template["path"]
        result: AnatomyTemplateResult = path_template_obj.format(
            {"root": anatomy.roots}
        )
        root_value = result.used_values.get("root")
        preferred_root_name = next(iter(root_value)) if root_value else None

        repre_names_low = {repre["name"].lower() for repre in filtered_repres}
        repre_ids_by_name = {}
        for name, repre_id in instance.data.get(
            "representationIds", {}
        ).items():
            if name.lower() not in repre_names_low:
                self.log.warning(
                    f"No representation named '{name}' to integrate,"
                    " its id in 'representationIds' is not used."
                )
            repre_ids_by_name[name.lower()] = repre_id

        prepared_representations = []
        for repre in filtered_repres:
            prepared = self.prepare_representation(
                repre,
                publish_template,
                existing_repres_by_name,
                instance.data["versionEntity"],
                instance_stagingdir,
                instance,
                repre_id=repre_ids_by_name.get(repre["name"].lower()),
            )
            for src, dst in prepared.transfers:
                file_transactions.add(src, dst)
            prepared_representations.append(prepared)

        resource_destinations = set()
        for files_type, copy_mode in (
            ("transfers", FileTransaction.MODE_COPY),
            ("hardlinks", FileTransaction.MODE_HARDLINK),
        ):
            for src, dst in instance.data.get(files_type, []):
                self._validate_path_in_project_roots(anatomy, dst)
                file_transactions.add(src, dst, mode=copy_mode)
                resource_destinations.add(os.path.abspath(dst))

        return _PreparedInstance(
            instance=instance,
            prepared_representations=prepared_representations,
            operations=operations,
            existing_repres_by_name=existing_repres_by_name,
            resource_destinations=resource_destinations,
            anatomy=anatomy,
            preferred_root_name=preferred_root_name,
        )

    def _prepare_representation_operations(
        self,
        context: pyblish.api.Context,
        prepared_instances: list[_PreparedInstance],
    ) -> None:
        project_name = context.data["projectName"]
        for prepared_instance in prepared_instances:
            instance = prepared_instance.instance
            anatomy = prepared_instance.anatomy
            resource_file_infos = self.get_files_info(
                prepared_instance.resource_destinations,
                anatomy,
                prepared_instance.preferred_root_name,
            )
            new_repre_entities = [
                p.representation
                for p in prepared_instance.prepared_representations
            ]
            new_repre_ids = {r["id"] for r in new_repre_entities}
            new_repre_names_low = {
                r["name"].lower() for r in new_repre_entities
            }
            append = instance.data.get("append", False)
            # Delete before create, representation names are unique per
            #   version and a replacing representation reuses the name
            for name, existing in (
                prepared_instance.existing_repres_by_name.items()
            ):
                if existing["id"] in new_repre_ids:
                    continue
                if append and name not in new_repre_names_low:
                    continue
                prepared_instance.operations.delete_entity(
                    project_name, "representation", existing["id"]
                )

            for prepared in prepared_instance.prepared_representations:
                repre_entity = prepared.representation
                repre_files = [
                    self._create_file_info(
                        dst, prepared.rootless_by_dst[str(dst)]
                    )
                    for _, dst in prepared.transfers
                ]
                repre_files += resource_file_infos
                repre_entity["files"] = repre_files
                update_data = prepared.repre_update_data
                if update_data is None:
                    prepared_instance.operations.create_entity(
                        project_name, "representation", repre_entity
                    )
                else:
                    update_data["files"] = repre_files
                    prepared_instance.operations.update_entity(
                        project_name,
                        "representation",
                        repre_entity["id"],
                        update_data,
                    )

            instance.data["published_representations"] = {
                p.representation["id"]: p.to_dict()
                for p in prepared_instance.prepared_representations
            }

    def filter_representations(
        self,
        instance: pyblish.api.Instance,
    ) -> list[PublishRepresentation]:
        """Filter representations to be integrated."""
        repres = instance.data.get("representations")
        if not repres:
            return []

        # Validate type of stored representations
        if not isinstance(repres, (list, tuple)):
            raise TypeError(
                "Instance 'representations' must be a list, "
                f"got: {type(repres)} {repres}"
            )

        # Filter representations
        filtered_repres: list[PublishRepresentation] = []
        for repre in repres:
            if "delete" in repre.get("tags", []):
                continue
            filtered_repres.append(repre)

        return filtered_repres

    def prepare_product(
        self,
        instance: pyblish.api.Instance,
        op_session: OperationsSession,
        project_name: str,
        existing_product_entity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        folder_entity = instance.data["folderEntity"]
        product_name = instance.data["productName"]
        product_type = instance.data["productType"]
        product_base_type = instance.data.get("productBaseType")
        if not product_base_type:
            product_base_type = product_type

        self.log.debug("Product: {}".format(product_name))

        # Get existing product if it exists
        # Define product data
        attributes = {}

        product_group = instance.data.get("productGroup")
        if product_group:
            attributes["productGroup"] = product_group
        elif existing_product_entity:
            # Preserve previous product group if new version does not set it
            product_group = existing_product_entity.get("attrib", {}).get(
                "productGroup"
            )
            if product_group is not None:
                attributes["productGroup"] = product_group

        product_id = None
        if existing_product_entity:
            product_id = existing_product_entity["id"]

        new_product_entity_kwargs = {
            "name": product_name,
            "folder_id": folder_entity["id"],
            "attribs": attributes,
            "entity_id": product_id,
            "product_base_type": product_base_type,
            "product_type": product_type,
        }

        if not is_product_base_type_supported():
            new_product_entity_kwargs.pop("product_base_type")
            if (
                product_base_type is not None
                and product_base_type != product_type
            ):
                self.log.warning((
                    "Product base type %s is not supported by the server, "
                    "but it's defined - and it differs from product type %s. "
                    "Using product base type as product type."
                ), product_base_type, product_type)

                new_product_entity_kwargs["product_type"] = (
                    product_base_type
                )

        product_entity = new_product_entity(**new_product_entity_kwargs)

        if existing_product_entity is None:
            # Create a new product
            self.log.info(
                "Product '%s' not found, creating ..." % product_name
            )
            op_session.create_entity(
                project_name, "product", product_entity
            )

        else:
            # Update existing product data with new data and set in database.
            # We also change the found product in-place so we don't need to
            # re-query the product afterwards
            update_data = prepare_changes(
                existing_product_entity, product_entity
            )
            op_session.update_entity(
                project_name,
                "product",
                product_entity["id"],
                update_data
            )

        self.log.debug(f"Prepared product: {product_name}")
        return product_entity

    def prepare_version(
        self,
        instance: pyblish.api.Instance,
        op_session: OperationsSession,
        product_entity: dict[str, Any],
        project_name: str,
        existing_version: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        version_number = instance.data["version"]
        task_id = None
        task_entity = instance.data.get("taskEntity")
        if task_entity:
            task_id = task_entity["id"]

        version_id = None
        if existing_version:
            version_id = existing_version["id"]

        all_version_data = self.create_version_data(instance)
        version_data = {}
        version_attributes = {}
        attr_defs = self._get_attributes_for_type(instance.context, "version")
        for key, value in all_version_data.items():
            if key in attr_defs:
                version_attributes[key] = value
            else:
                version_data[key] = value

        host_name = instance.context.data["hostName"]
        version_data["host_name"] = host_name

        tags = instance.data.get("versionTags")
        if tags is not None:
            # Check if tags is an iterable.
            if not isinstance(tags, (list, tuple, set)):
                raise PublishError(
                    "Tags must be an iterable."
                    f" Instead got type {type(tags)}"
                )
            # Error if not all are string.
            if not all(isinstance(tag, str) for tag in tags):
                raise PublishError(
                    "Version tags must be an iterable of strings. "
                    f"Got: {type(tags)}"
                )
            # Force the type to be list for the new_version_entity call.
            tags = list(tags)

        version_entity = new_version_entity(
            version_number,
            product_entity["id"],
            task_id=task_id,
            status=instance.data.get("status"),
            data=version_data,
            attribs=version_attributes,
            entity_id=version_id,
            tags=tags,
        )

        if existing_version:
            self.log.debug("Updating existing version ...")
            update_data = prepare_changes(existing_version, version_entity)
            op_session.update_entity(
                project_name,
                "version",
                version_entity["id"],
                update_data
            )
        else:
            self.log.debug("Creating new version ...")
            op_session.create_entity(
                project_name, "version", version_entity
            )

        self.log.debug(
            "Prepared version: v{0:03d}".format(version_entity["version"])
        )

        return version_entity

    def _validate_repre_files(
        self,
        files: str | list[str] | tuple[str, ...] | None,
        is_sequence_representation: bool,
    ) -> None:
        """Validate representation files before transfer preparation.

        Check if files contain only filenames instead of full paths and check
        if sequence don't contain more than one sequence or has remainders.

        Args:
            files (Union[str, List[str]]): Files from representation.
            is_sequence_representation (bool): Files are for sequence.

        Raises:
            PublishError: If validations don't pass.

        """
        if not files:
            return

        if not is_sequence_representation:
            if not isinstance(files, str):
                raise PublishError(
                    "Single-file representation must contain a filename."
                )
            files = [files]

        for fname in files:
            if os.path.isabs(fname):
                raise PublishError(
                    f"Representation file names contains full paths: {fname}"
                )

        if not is_sequence_representation:
            return

        src_collections, remainders = get_file_collections(files)
        if len(src_collections) != 1 or remainders:
            raise PublishError((
                "Files of representation does not contain proper"
                " sequence files.\nCollected collections: {}"
                "\nCollected remainders: {}"
            ).format(
                ", ".join([str(col) for col in src_collections]),
                ", ".join([str(rem) for rem in remainders])
            ))

    def prepare_representation(
        self,
        repre: PublishRepresentation,
        publish_template: Any,
        existing_repres_by_name: dict[str, dict[str, Any]],
        version_entity: dict[str, Any],
        instance_stagingdir: str | None,
        instance: pyblish.api.Instance,
        repre_id: str | None = None,
    ) -> _PreparedRepresentation:
        # pre-flight validations
        if repre["ext"].startswith("."):
            raise PublishError(
                f"Extension must not start with a dot '.': {repre['ext']}"
            )

        repre_transfers = repre.get("transfers")
        if repre_transfers:
            raise PublishError(
                "Representation is not allowed to have transfers"
                "data before integration. They are computed in "
                f"the integrator. Got: {repre_transfers}"
            )

        # create template data for Anatomy
        template_data = copy.deepcopy(instance.data["anatomyData"])

        # required representation keys
        files = repre["files"]
        template_data["representation"] = repre["name"]
        template_data["ext"] = repre["ext"]

        # allow overwriting existing version
        template_data["version"] = version_entity["version"]

        # add template data for colorspaceData
        colorspace = get_colorspace_template_value(
            repre.get("colorspaceData")
        )
        if colorspace:
            template_data["colorspace"] = colorspace

        stagingdir = repre.get("stagingDir")
        if not stagingdir:
            # Fall back to instance staging dir if not explicitly
            # set for representation in the instance
            self.log.debug((
                "Representation uses instance staging dir: {}"
            ).format(instance_stagingdir))
            stagingdir = instance_stagingdir

        if not stagingdir:
            raise PublishError(
                f"No staging directory set for representation: {repre}."
            )

        # optionals
        # retrieve additional anatomy data from representation if exists
        for key, anatomy_key in {
            # Representation Key: Anatomy data key
            "resolutionWidth": "resolution_width",
            "resolutionHeight": "resolution_height",
            "fps": "fps",
            "outputName": "output",
            "originalBasename": "originalBasename"
        }.items():
            # Allow to take value from representation
            # if not found also consider instance.data
            value = repre.get(key)
            if value is None:
                value = instance.data.get(key)

            if value is not None:
                template_data[anatomy_key] = value

        anatomy = instance.context.data["anatomy"]
        path_template_obj = publish_template["path"]
        template = path_template_obj.template.replace("\\", "/")

        is_udim = bool(repre.get("udim"))

        # handle publish in place
        if "{originalDirname}" in template:
            # store as originalDirname only original value without project root
            # if instance collected originalDirname is present, it should be
            # used for all represe
            # from temp to final
            original_directory = (
                instance.data.get("originalDirname") or stagingdir)
            _rootless = self.get_rootless_path(anatomy, original_directory)
            if _rootless == original_directory:
                raise PublishError(
                    f"Destination path '{original_directory}'"
                    f" must be in project directory."
                )
            relative_path_start = _rootless.rfind('}') + 2
            without_root = _rootless[relative_path_start:]
            template_data["originalDirname"] = without_root

        is_sequence_representation = isinstance(files, (list, tuple))
        if is_sequence_representation:
            self.log.debug(
                f"Handling sequence representation {repre['name']}: "
                f"{len(files)} files"
            )
        else:
            self.log.debug(
                f"Handling single file representation {repre['name']}: {files}"
            )
        self._validate_repre_files(files, is_sequence_representation)

        # Output variables of conditions below:
        # - transfers (List[Tuple[str, str]]): src -> dst filepaths to copy
        # - repre_context (Dict[str, Any]): context data used to fill template
        # - template_data (Dict[str, Any]): source data used to fill template
        #   - to add required data to 'repre_context' not used for
        #       formatting

        # Treat template with 'orignalBasename' in special way
        transfers: list[tuple[str, str]]
        # First filled path template, used to know which root was used
        first_filled: AnatomyTemplateResult | None = None
        if "{originalBasename}" in template:
            # Remove 'frame' from template data
            template_data.pop("frame", None)

            # Find out first frame string value
            first_index_padded = None
            if not is_udim and is_sequence_representation:
                col = get_file_collections(files)[0][0]
                sorted_frames = tuple(sorted(col.indexes))
                # First frame used for end value
                first_frame = sorted_frames[0]
                # Get last frame for padding
                last_frame = sorted_frames[-1]
                # Use padding from collection of length of last frame as string
                padding = max(col.padding, len(str(last_frame)))
                first_index_padded = get_frame_padded(
                    frame=first_frame,
                    padding=padding
                )

            # Convert files to list for single file as remaining part is only
            #   transfers creation (iteration over files)
            if not is_sequence_representation:
                files = [files]

            ext_suffix = f".{repre['ext']}".lower()
            repre_context = None
            transfers = []
            for src_file_name in files:
                if src_file_name.lower().endswith(ext_suffix):
                    basename = src_file_name[:-len(ext_suffix)]
                else:
                    basename, _ = os.path.splitext(src_file_name)
                template_data["originalBasename"] = basename

                dst = path_template_obj.format_strict(template_data)
                src = os.path.join(stagingdir, src_file_name)
                transfers.append((src, dst))
                if repre_context is None:
                    first_filled = dst
                    repre_context = dst.used_values

            repre_context: dict[str, Any]
            if not is_udim and first_index_padded is not None:
                repre_context["frame"] = first_index_padded

        elif is_sequence_representation:
            # Collection of files (sequence)
            src_collections, _remainder = get_file_collections(files)

            src_collection = src_collections[0]
            destination_indexes = list(src_collection.indexes)

            destination_padding: int
            if is_udim:
                # UDIM should at be four digits
                destination_padding = 4
            else:
                # Change padding for frames to match anatomy template
                destination_padding = anatomy.templates_obj.frame_padding

                # If the representation has `frameStart` set it renumbers the
                # frame indices of the published collection. It will start from
                # that `frameStart` index instead. Thus if that frame start
                # differs from the collection we want to shift the destination
                # frame indices from the source collection.
                # In case source are published in place we need to
                # skip renumbering
                repre_frame_start = repre.get("frameStart")
                explicit_frames = instance.data.get("hasExplicitFrames", False)
                if not explicit_frames and repre_frame_start is not None:
                    index_frame_start = int(repre_frame_start)
                    # Shift destination sequence to the start frame
                    destination_indexes = [
                        index_frame_start + idx
                        for idx in range(len(destination_indexes))
                    ]

            # To construct the destination template with anatomy we require
            # a Frame or UDIM tile set for the template data. We use the first
            # index of the destination for that because that could've shifted
            # from the source indexes, etc.
            first_index_padded = get_frame_padded(
                frame=destination_indexes[0],
                padding=destination_padding
            )

            # Construct destination collection from template
            repre_context = None
            dst_filepaths = []
            for index in destination_indexes:
                if is_udim:
                    template_data["udim"] = index
                else:
                    template_data["frame"] = index
                template_filled = path_template_obj.format_strict(
                    template_data
                )
                dst_filepaths.append(template_filled)
                if repre_context is None:
                    self.log.debug(
                        "Template filled: {}".format(str(template_filled))
                    )
                    first_filled = template_filled
                    repre_context = template_filled.used_values

            # Make sure context contains frame
            # NOTE: Frame would not be available only if template does not
            #   contain '{frame}' in template -> Do we want support it?
            repre_context: dict[str, Any]
            if not is_udim:
                repre_context["frame"] = first_index_padded

            # store renderlayer in context if it exists
            # to be later used for example by delivery templates
            if instance.data.get("renderlayer"):
                repre_context["renderlayer"] = instance.data["renderlayer"]

            # Update the destination indexes and padding
            dst_collection = get_file_collections(dst_filepaths)[0][0]
            dst_collection.padding = destination_padding
            if len(src_collection.indexes) != len(dst_collection.indexes):
                raise PublishError(
                    "This is a bug. Source sequence frames length"
                    " does not match integration frames length"
                )

            # Multiple file transfers
            transfers = []
            for src_file_name, dst in zip(src_collection, dst_collection):
                src = os.path.join(stagingdir, src_file_name)
                transfers.append((src, dst))

        else:
            # Single file
            # Manage anatomy template data
            template_data.pop("frame", None)
            if is_udim:
                template_data["udim"] = repre["udim"][0]
            # Construct destination filepath from template
            template_filled = path_template_obj.format_strict(template_data)
            first_filled = template_filled
            repre_context = template_filled.used_values
            dst = os.path.normpath(template_filled)

            # Single file transfer
            src = os.path.join(stagingdir, files)
            transfers = [(src, dst)]

        if repre_context is None:
            raise PublishError(
                "Could not determine representation context."
            )

        # Resolve rootless paths now, using the root the publish template
        #   was filled with, instead of guessing the root from the
        #   absolute path after the transfer.
        used_root = self._get_used_root(anatomy, first_filled)
        rootless_by_dst = {
            str(dst): self._get_rootless_destination(anatomy, used_root, dst)
            for _, dst in transfers
        }

        # todo: Are we sure the assumption each representation
        #       ends up in the same folder is valid?
        if not instance.data.get("publishDir"):
            template_obj = publish_template["directory"]
            template_filled = template_obj.format_strict(template_data)
            instance.data["publishDir"] = template_filled

        for key in self.db_representation_context_keys:
            # Also add these values to the context even if not used by the
            # destination template
            value = template_data.get(key)
            if value is not None:
                repre_context[key] = value

        # Keep only username
        # NOTE This is to avoid storing all user attributes and data
        #   to representation
        if "user" not in repre_context:
            repre_context["user"] = {
                "name": template_data["user"]["name"]
            }

        # Use the id assigned by a publish plugin, otherwise use previous
        #   representation's id if there is a name match
        existing = existing_repres_by_name.get(repre["name"].lower())
        if repre_id is not None:
            if (
                not isinstance(repre_id, str)
                or not re.fullmatch(r"[0-9a-f]{32}", repre_id)
            ):
                raise PublishError(
                    f"Invalid id {repre_id!r} for representation"
                    f" '{repre['name']}' in 'representationIds'."
                    " Expected 32 lowercase hex characters."
                )
            if existing and existing["id"] != repre_id:
                self.log.info(
                    f"Replacing representation '{repre['name']}'"
                    f" {existing['id']} with {repre_id}."
                )
                existing = None
        elif existing:
            repre_id = existing["id"]

        # Store first transferred destination as published path data
        # - used primarily for reviews that are integrated to custom modules
        # TODO we should probably store all integrated files
        #   related to the representation?
        published_path = transfers[0][1]
        repre["published_path"] = published_path

        # todo: `repre` is not the actual `representation` entity
        #       we should simplify/clarify difference between data above
        #       and the actual representation entity for the database
        attr_defs = self._get_attributes_for_type(
            instance.context, "representation"
        )
        attributes = {"path": published_path, "template": template}
        data = {"context": repre_context}
        for key, value in repre.get("data", {}).items():
            if key in attr_defs:
                attributes[key] = value
            else:
                data[key] = value

        # add colorspace data if any exists on representation
        if repre.get("colorspaceData"):
            data["colorspaceData"] = repre["colorspaceData"]

        repre_entity = new_representation_entity(
            name=repre["name"],
            version_id=version_entity["id"],
            files=[],  # files are filled afterward
            data=data,
            attribs=attributes,
            entity_id=repre_id
        )
        update_data = None
        if existing is not None:
            update_data = prepare_changes(existing, repre_entity)

        return _PreparedRepresentation(
            representation=repre_entity,
            repre_update_data=update_data,
            anatomy_data=template_data,
            transfers=transfers,
            # todo: avoid the need for 'published_files' used by Integrate Hero
            # backwards compatibility
            published_files=[dst_path for _, dst_path in transfers],
            rootless_by_dst=rootless_by_dst,
        )

    def create_version_data(
        self,
        instance: pyblish.api.Instance,
    ) -> dict[str, Any]:
        """Create the data dictionary for the version

        Args:
            instance: the current instance being published

        Returns:
            dict: the required information for version["data"]
        """

        context = instance.context

        # create relative source path for DB
        if "source" in instance.data:
            source = instance.data["source"]
        else:
            source = context.data["currentFile"]
            anatomy = instance.context.data["anatomy"]
            source = self.get_rootless_path(anatomy, source)
        self.log.debug("Source: {}".format(source))

        version_data: dict[str, Any] = {
            "families": get_instance_families(instance),
            "time": context.data["time"],
            "author": context.data["user"],
            "source": source,
            "comment": instance.data["comment"],
            "machine": context.data.get("machine"),
            "fps": instance.data.get("fps", context.data.get("fps"))
        }

        # todo: preferably we wouldn't need this "if dict" etc. logic and
        #       instead be able to rely what the input value is if it's set.
        intent_value = context.data.get("intent")
        if intent_value and isinstance(intent_value, dict):
            intent_value = intent_value.get("value")

        if intent_value:
            version_data["intent"] = intent_value

        # Include optional data if present in
        optionals = [
            "frameStart", "frameEnd",
            "handleEnd", "handleStart",
            "step",
            "resolutionWidth", "resolutionHeight",
            "pixelAspect",
            "sourceHashes"
        ]
        for key in optionals:
            if key in instance.data:
                version_data[key] = instance.data[key]

        # Include instance.data[versionData] directly
        version_data_instance = instance.data.get("versionData")
        if version_data_instance:
            version_data.update(version_data_instance)

        return version_data

    def get_template_name(self, instance: pyblish.api.Instance) -> str:
        """Return anatomy template name to use for integration"""
        return get_publish_template_name_for_instance(
            instance, logger=self.log
        )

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

    def get_files_info(
        self,
        filepaths: Iterable[str],
        anatomy: Anatomy,
        prefered_root_name: str | None,
    ) -> list[dict[str, Any]]:
        """Prepare 'files' info portion for representations.

        Arguments:
            filepaths (Iterable[str]): List of transferred file paths.
            anatomy (Anatomy): Project anatomy.
            prefered_root_name (str | None): If set, it will be tried as first
                option for rootless path.

        Returns:
            list[dict[str, Any]]: Representation 'files' information.

        """
        obj_root = None
        if prefered_root_name:
            obj_root = anatomy.roots[prefered_root_name]
        file_infos = []
        for filepath in filepaths:
            file_info = self.prepare_file_info(
                filepath, anatomy, obj_root
            )
            file_infos.append(file_info)
        return file_infos

    def prepare_file_info(
        self,
        path: str,
        anatomy: Anatomy,
        root: AnatomyRoot | None,
    ) -> dict[str, Any]:
        """ Prepare information for one file (asset or resource)

        Arguments:
            path (str): Destination url of published file.
            anatomy (Anatomy): Project anatomy part from instance.
            root (AnatomyRoot | None): If set, it will be tried as first
                option for rootless path.

        Returns:
            dict[str, Any]: Representation file info dictionary.

        """
        rootless_path = self._get_rootless_destination(anatomy, root, path)
        return self._create_file_info(path, rootless_path)

    def _get_used_root(
        self,
        anatomy: Anatomy,
        template_result: AnatomyTemplateResult | None,
    ) -> AnatomyRoot | None:
        """Get the anatomy root that was used to fill a template.

        Args:
            anatomy (Anatomy): Project anatomy.
            template_result (AnatomyTemplateResult | None): Filled template.

        Returns:
            AnatomyRoot | None: Used root, or None if it can't be determined
                (e.g. template does not use exactly one root).

        """
        if template_result is None:
            return None
        used_root = template_result.used_values.get("root")
        if not isinstance(used_root, dict) or len(used_root) != 1:
            return None
        root_name = next(iter(used_root))
        return anatomy.roots.get(root_name)

    def _get_rootless_destination(
        self,
        anatomy: Anatomy,
        root: AnatomyRoot | None,
        path: str,
    ) -> str:
        """Get rootless path, trying the given root first.

        Args:
            anatomy (Anatomy): Project anatomy.
            root (AnatomyRoot | None): Root to try first.
            path (str): Absolute path.

        Returns:
            str: Rootless path, or the input path if no root matched.

        """
        if root is not None:
            success, rootless_path = root.find_root_template_from_path(path)
            if success:
                return rootless_path
        return self.get_rootless_path(anatomy, path)

    def _create_file_info(
        self, path: str, rootless_path: str
    ) -> dict[str, Any]:
        """Create representation file info for an integrated file.

        Size and hash are read from the destination, so this must be
        called after the file was transferred.

        Args:
            path (str): Absolute destination path of the published file.
            rootless_path (str): Rootless destination path.

        Returns:
            dict[str, Any]: Representation file info dictionary.

        """
        return {
            "id": create_entity_id(),
            "name": os.path.basename(path),
            "path": rootless_path,
            "size": os.path.getsize(path),
            "hash": source_hash(path),
            "hash_type": "op3",
        }

    def _validate_path_in_project_roots(
        self,
        anatomy: Anatomy,
        file_path: str,
    ) -> None:
        """Checks if 'file_path' starts with any of the roots.

        Used to check that published path belongs to project, eg. we are not
        trying to publish to local only folder.
        Args:
            anatomy (Anatomy): Project anatomy.
            file_path (str): Filepath.

        Raises:
            PublishError: When failed to find root for the path.

        """
        path = self.get_rootless_path(anatomy, file_path)
        if not path:
            raise PublishError(
                f"Destination path '{file_path}' must be in project dir"
            )

    def _get_attributes_for_type(
        self,
        context: pyblish.api.Context,
        entity_type: str,
    ) -> dict[str, Any]:
        return self._get_attributes_by_type(context)[entity_type]

    def _get_attributes_by_type(
        self,
        context: pyblish.api.Context,
    ) -> dict[str, dict[str, Any]]:
        attributes = context.data.get("ayonAttributes")
        if attributes is None:
            attributes = {}
            for key in (
                "project",
                "folder",
                "product",
                "version",
                "representation",
            ):
                attributes[key] = get_attributes_for_type(key)
            context.data["ayonAttributes"] = attributes
        return attributes
