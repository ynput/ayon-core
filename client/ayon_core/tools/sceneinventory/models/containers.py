import json
import uuid
import collections

import ayon_api
from ayon_api.graphql import GraphQlQuery

from ayon_core.lib import Logger
from ayon_core.tools.common_models.projects import StatusStates


_log = Logger.get_logger(__name__)


# --- Implementation that should be in ayon-python-api ---
# The implementation is not available in all versions of ayon-python-api.
RepresentationHierarchy = collections.namedtuple(
    "RepresentationHierarchy",
    ("folder", "product", "version", "representation")
)


def representations_parent_ids_qraphql_query():
    query = GraphQlQuery("RepresentationsHierarchyQuery")

    project_name_var = query.add_variable("projectName", "String!")
    repre_ids_var = query.add_variable("representationIds", "[String!]")

    project_field = query.add_field("project")
    project_field.set_filter("name", project_name_var)

    repres_field = project_field.add_field_with_edges("representations")
    repres_field.add_field("id")
    repres_field.add_field("name")
    repres_field.set_filter("ids", repre_ids_var)
    version_field = repres_field.add_field("version")
    version_field.add_field("id")
    version_field.add_field("author")
    version_field.add_field("createdAt")
    version_field.add_field("thumbnailId")
    version_field.add_field("tags")
    version_field.add_field("allAttrib")
    product_field = version_field.add_field("product")
    product_field.add_field("id")
    product_field.add_field("name")
    product_field.add_field("productType")
    product_field.add_field("tags")
    product_field.add_field("allAttrib")
    folder_field = product_field.add_field("folder")
    folder_field.add_field("id")
    folder_field.add_field("path")
    return query


def get_representations_hierarchy(project_name, representation_ids):
    """Find representations parents by representation id.

    Representation parent entities up to project.

    Args:
         project_name (str): Project where to look for entities.
         representation_ids (Iterable[str]): Representation ids.

    Returns:
        dict[str, RepresentationParents]: Parent entities by
            representation id.

    """
    if not representation_ids:
        return {}

    repre_ids = set(representation_ids)
    output = {
        repre_id: RepresentationHierarchy(None, None, None, None)
        for repre_id in representation_ids
    }

    query = representations_parent_ids_qraphql_query()
    query.set_variable_value("projectName", project_name)
    query.set_variable_value("representationIds", list(repre_ids))

    con = ayon_api.get_server_api_connection()
    try:
        parsed_data = query.query(con)
        project = parsed_data["project"]
    except Exception:
        # Query can fail e.g. because of missing access to the project,
        #   or because the project does not exist (was renamed/removed).
        # Treat it the same as "nothing found" instead of letting it
        #   propagate and break the whole scene inventory refresh.
        _log.error(
            "Failed to query representations hierarchy for project"
            f" '{project_name}'.",
            exc_info=True
        )
        return output

    if project is None:
        _log.warning(
            f"Project '{project_name}' does not exist or is not"
            " accessible. Treating its representations as not found."
        )
        return output

    for repre in project["representations"]:
        repre_id = repre["id"]
        version = repre.pop("version")
        product = version.pop("product")
        folder = product.pop("folder")

        output[repre_id] = RepresentationHierarchy(
            folder, product, version, repre
        )

    return output
# --- END of ayon-python-api implementation ---


class ContainerItem:
    """Item of a container or of one of its load instances.

    Load instance items have their own item id, 'container_id' and
        'load_instance_id' point to the load instance. They show the
        version of their container.
    """
    def __init__(
        self,
        representation_id,
        loader_name,
        label,
        object_name,
        item_id,
        project_name,
        version_locked,
        parent_item_id=None,
        load_instance_id=None,
    ):
        self.representation_id = representation_id
        self.loader_name = loader_name
        self.label = label
        self.object_name = object_name
        self.item_id = item_id
        self.project_name = project_name
        self.version_locked = version_locked
        self.parent_item_id = parent_item_id
        self.load_instance_id = load_instance_id

    @classmethod
    def from_load_container(cls, container):
        return cls(
            representation_id=container.representation_id,
            loader_name=container.load_plugin_identifier,
            label=container.label,
            object_name=container.scene_identifier,
            item_id=container.id,
            project_name=container.project_name,
            version_locked=container.version_locked,
            parent_item_id=container.parent_scene_identifier,
        )

    @classmethod
    def from_load_instance(cls, container_item, load_instance):
        """Item of a load instance of a container.

        The version lock belongs to the container. Updating a load instance
            is explicit, so its item is never locked.
        """
        return cls(
            representation_id=container_item.representation_id,
            loader_name=container_item.loader_name,
            label=load_instance.label,
            object_name=load_instance.id,
            item_id=f"{container_item.item_id}|{load_instance.id}",
            project_name=container_item.project_name,
            version_locked=False,
            parent_item_id=container_item.item_id,
            load_instance_id=load_instance.id,
        )

    @property
    def container_id(self):
        """Id of the container the item changes."""
        if self.load_instance_id is None:
            return self.item_id
        return self.parent_item_id


class RepresentationInfo:
    def __init__(
        self,
        folder_id,
        folder_path,
        product_id,
        product_name,
        product_type,
        product_type_icon,
        product_group,
        version_id,
        representation_name,
        product_attrib=None,
        version_attrib=None,
        product_tags=None,
        version_tags=None,
        version_author=None,
        version_created_at=None,
        version_thumbnail_id=None,
    ):
        self.folder_id = folder_id
        self.folder_path = folder_path
        self.product_id = product_id
        self.product_name = product_name
        self.product_type = product_type
        self.product_type_icon = product_type_icon
        self.product_group = product_group
        self.version_id = version_id
        self.representation_name = representation_name
        self.product_attrib = product_attrib or {}
        self.version_attrib = version_attrib or {}
        self.product_tags = product_tags or []
        self.version_tags = version_tags or []
        self.version_author = version_author
        self.version_created_at = version_created_at
        self.version_thumbnail_id = version_thumbnail_id
        self._is_valid = None

    @property
    def is_valid(self):
        if self._is_valid is None:
            self._is_valid = (
                self.folder_id is not None
                and self.product_id is not None
                and self.version_id is not None
                and self.representation_name is not None
            )
        return self._is_valid

    @classmethod
    def new_invalid(cls):
        return cls(
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        )


class VersionItem:
    def __init__(
        self,
        version_id: str,
        product_id: str,
        version: int,
        status: str,
        is_latest: bool,
        is_last_approved: bool,
    ):
        self.version_id: str = version_id
        self.product_id: str = product_id
        self.version: int = version
        self.status: str = status
        self.is_latest: bool = is_latest
        self.is_last_approved: bool = is_last_approved

    @property
    def is_hero(self):
        return self.version < 0

    @classmethod
    def from_entity(cls, version_entity, is_latest, is_last_approved):
        return cls(
            version_id=version_entity["id"],
            product_id=version_entity["productId"],
            version=version_entity["version"],
            status=version_entity["status"],
            is_latest=is_latest,
            is_last_approved=is_last_approved,
        )


class ContainersModel:
    def __init__(self, controller):
        self._controller = controller
        self._items_cache = None
        self._containers_state = {}
        self._container_items_by_id = {}
        self._version_items_by_product_id = {}
        self._repre_info_by_id = {}
        self._full_name_by_username = {}
        self._log = Logger.get_logger("ContainersModel")

    def reset(self, force=False):
        self._items_cache = None
        self._container_items_by_id = {}
        self._version_items_by_product_id = {}
        self._repre_info_by_id = {}
        if force:
            self._full_name_by_username = {}

    def get_containers(self):
        """Host records of the containers, e.g. for inventory actions.

        Containers without a host record are skipped.
        """
        self._update_cache()
        return list(
            self.get_containers_by_item_ids(
                self._container_items_by_id
            ).values()
        )

    def get_containers_by_item_ids(self, item_ids):
        """Host records by item id, items without a record are skipped."""
        output = {}
        for item_id, container in self.get_load_containers(item_ids).items():
            # Actions of a load instance would change its whole container
            if container is None or container.id != item_id:
                continue
            record = container.transient_data.get("host_record")
            if record is not None:
                output[item_id] = record
        return output

    def get_load_containers(self, item_ids):
        """Containers to run an operation on, by item id.

        The scene is listed again, its nodes may be gone or belong to
            another scene since the inventory was refreshed. None for items
            the scene doesn't have anymore as the inventory shows them.
        """
        self._update_cache()
        containers = self._list_scene_containers()
        state = self._get_containers_state(containers)
        output = {}
        for item_id in item_ids:
            item = self._container_items_by_id.get(item_id)
            container = containers.get(item.container_id) if item else None
            if (
                container is None
                or item_id not in state
                or state[item_id] != self._containers_state.get(item_id)
            ):
                self._log.warning(
                    f"Container '{item_id}' has changed in the scene since"
                    " the inventory was refreshed."
                )
                container = None
            output[item_id] = container
        return output

    def have_containers_changed(self) -> bool:
        """Whether the scene has other containers than the listed ones.

        Lists the scene, without server queries.
        """
        containers = self._list_scene_containers()
        return self._get_containers_state(containers) != self._containers_state

    def _list_scene_containers(self):
        load_context = self._controller.get_load_context()
        load_context.reset_containers()
        return load_context.get_containers()

    @staticmethod
    def _get_containers_state(containers):
        """What the inventory shows of the scene, by item id."""
        state = {
            container_id: (
                container.label,
                container.load_plugin_identifier,
                container.project_name,
                container.representation_id,
                container.version_locked,
                container.parent_scene_identifier,
            )
            for container_id, container in containers.items()
        }
        for container in containers.values():
            for load_instance in container.load_instances:
                item_id = f"{container.id}|{load_instance.id}"
                state[item_id] = (
                    load_instance.label, container.representation_id
                )
        return state

    def get_container_items(self):
        self._update_cache()
        return list(self._items_cache)

    def get_container_items_by_id(self, item_ids):
        self._update_cache()
        return {
            item_id: self._container_items_by_id.get(item_id)
            for item_id in item_ids
        }

    def get_representation_info_items(self, project_name, representation_ids):
        output = {}
        missing_repre_ids = set()
        icons_mapping = self._controller.get_product_type_icons_mapping(
            project_name
        )
        for repre_id in representation_ids:
            try:
                uuid.UUID(repre_id)
            except (ValueError, TypeError, AttributeError):
                output[repre_id] = RepresentationInfo.new_invalid()
                continue
            # Cache key contains project name and representation id
            repre_info = self._repre_info_by_id.get((project_name, repre_id))
            if repre_info is None:
                missing_repre_ids.add(repre_id)
            else:
                output[repre_id] = repre_info
        if not missing_repre_ids:
            return output

        repre_hierarchy_by_id = get_representations_hierarchy(
            project_name, missing_repre_ids
        )
        for repre_id, repre_hierarchy in repre_hierarchy_by_id.items():
            kwargs = {
                "folder_id": None,
                "folder_path": None,
                "product_id": None,
                "product_name": None,
                "product_type": None,
                "product_type_icon": None,
                "product_group": None,
                "version_id": None,
                "representation_name": None,
            }
            folder = repre_hierarchy.folder
            product = repre_hierarchy.product
            version = repre_hierarchy.version
            repre = repre_hierarchy.representation
            if folder:
                kwargs["folder_id"] = folder["id"]
                kwargs["folder_path"] = folder["path"]
            if product:
                product_type = product["productType"]
                product_base_type = product.get("productBaseType")
                icon = icons_mapping.get_icon(
                    product_base_type=product_base_type,
                    product_type=product_type,
                )
                product_attrib = json.loads(product["allAttrib"])
                group = product_attrib.get("productGroup")
                kwargs["product_id"] = product["id"]
                kwargs["product_name"] = product["name"]
                kwargs["product_type"] = product["productType"]
                kwargs["product_type_icon"] = icon
                kwargs["product_group"] = group
                kwargs["product_attrib"] = product_attrib
                kwargs["product_tags"] = product["tags"]
            if version:
                kwargs["version_id"] = version["id"]
                kwargs["version_attrib"] = json.loads(version["allAttrib"])
                kwargs["version_tags"] = version["tags"]
                kwargs["version_author"] = version["author"]
                kwargs["version_created_at"] = version["createdAt"]
                kwargs["version_thumbnail_id"] = version["thumbnailId"]
            if repre:
                kwargs["representation_name"] = repre["name"]

            repre_info = RepresentationInfo(**kwargs)
            self._repre_info_by_id[(project_name, repre_id)] = repre_info
            output[repre_id] = repre_info
        return output

    def get_user_full_names(self, usernames):
        """Full names of users, also of users without project access.

        Returns:
            dict[str, str]: Full name by username, empty when not set.

        """
        missing = set(usernames) - set(self._full_name_by_username)
        if missing:
            for user in ayon_api.get_users(
                usernames=missing, fields={"name", "attrib.fullName"}
            ):
                self._full_name_by_username[user["name"]] = (
                    user["attrib"].get("fullName") or ""
                )
            for username in missing:
                self._full_name_by_username.setdefault(username, "")
        return {
            username: self._full_name_by_username[username]
            for username in usernames
        }

    def get_version_items(self, project_name, product_ids):
        if not product_ids:
            return {}
        missing_ids = {
            product_id
            for product_id in product_ids
            if (project_name, product_id)
            not in self._version_items_by_product_id
        }
        if missing_ids:
            status_items_by_name = {
                status_item.name: status_item
                for status_item in self._controller.get_project_status_items(
                    project_name
                )
            }

            def version_sorted(entity):
                return entity["version"]

            version_entities_by_product_id = {
                product_id: []
                for product_id in missing_ids
            }

            version_entities = list(ayon_api.get_versions(
                project_name,
                product_ids=missing_ids,
                fields={"id", "version", "productId", "status"}
            ))
            version_entities.sort(key=version_sorted)
            for version_entity in version_entities:
                product_id = version_entity["productId"]
                version_entities_by_product_id[product_id].append(
                    version_entity
                )

            for product_id, version_entities in (
                version_entities_by_product_id.items()
            ):
                cache_key = (project_name, product_id)
                if not version_entities:
                    # Product does not actually exist (or has no versions)
                    #   in this project - e.g. a stale/mismatched
                    #   project name on a container.
                    self._version_items_by_product_id[cache_key] = {}
                    continue

                last_version = abs(version_entities[-1]["version"])
                last_approved_id = None
                for version_entity in version_entities:
                    status_item = status_items_by_name.get(
                        version_entity["status"]
                    )
                    if status_item is None:
                        continue
                    if status_item.state == StatusStates.done:
                        last_approved_id = version_entity["id"]

                version_items_by_id = {
                    entity["id"]: VersionItem.from_entity(
                        entity,
                        abs(entity["version"]) == last_version,
                        entity["id"] == last_approved_id
                    )
                    for entity in version_entities
                }
                self._version_items_by_product_id[cache_key] = (
                    version_items_by_id
                )

        return {
            product_id: dict(
                self._version_items_by_product_id[(project_name, product_id)]
            )
            for product_id in product_ids
        }

    def _break_parent_cycles(self, items_by_id):
        """List containers that are their own ancestor at the top level.

        No row would be at the top level otherwise, which hides them all.
        """
        for item_id, item in items_by_id.items():
            parent_ids = set()
            parent_id = item.parent_item_id
            while parent_id in items_by_id and parent_id not in parent_ids:
                parent_ids.add(parent_id)
                parent_id = items_by_id[parent_id].parent_item_id
            if item_id in parent_ids:
                self._log.warning(
                    f"Container '{item_id}' is a parent of itself."
                )
                item.parent_item_id = None

    def _update_cache(self):
        if self._items_cache is not None:
            return

        containers = {}
        try:
            load_context = self._controller.get_load_context()
            containers = load_context.get_containers()
        except Exception:
            self._log.error("Failed to get containers", exc_info=True)

        container_items = []
        container_items_by_id = {}
        invalid_ids_mapping = {}
        for container in containers.values():
            try:
                item = ContainerItem.from_load_container(container)
                repre_id = item.representation_id
                try:
                    uuid.UUID(repre_id)
                except (ValueError, TypeError, AttributeError):
                    self._log.warning(
                        "Container contains invalid representation id."
                        f"\n{container}"
                    )
                    # Fake not existing representation id so container
                    #   is shown in UI but as invalid
                    item.representation_id = invalid_ids_mapping.setdefault(
                        repre_id, uuid.uuid4().hex
                    )
                load_instance_items = [
                    ContainerItem.from_load_instance(item, load_instance)
                    for load_instance in container.load_instances
                ]

            except Exception:
                # skip item if required data are missing
                self._log.warning(
                    "Failed to create container item", exc_info=True
                )
                continue

            for container_item in (item, *load_instance_items):
                container_items_by_id[container_item.item_id] = container_item
                container_items.append(container_item)

        self._break_parent_cycles(container_items_by_id)
        self._containers_state = self._get_containers_state(containers)
        self._container_items_by_id = container_items_by_id
        self._items_cache = container_items
