from __future__ import annotations

import typing
from dataclasses import dataclass
from typing import Any, Iterable

import ayon_api

if typing.TYPE_CHECKING:
    from .projects import ProjectsModel
    from .users import UsersModel


@dataclass
class PublishedVersionItem:
    """Version that was published from a workfile.

    Attributes:
        version_id (str): Version id.
        version (int): Version number.
        product_name (str): Name of the product of the version.
        folder_path (str): Path of the folder of the product.
        product_icon (dict[str, Any]): Icon definition of the product
            base type.
        status (str): Status of the version.
        status_color (str | None): Color of the status, None if the
            status is not defined on the project.
        status_icon (str | None): Icon of the status.
        author (str | None): Username of the user who published it.
        author_full_name (str | None): Full name of the user.
        created_at (str): Date of the publish in ISO format.

    """
    version_id: str
    version: int
    product_name: str
    folder_path: str
    product_icon: dict[str, Any]
    status: str
    status_color: str | None
    status_icon: str | None
    author: str | None
    author_full_name: str | None
    created_at: str

    def to_data(self) -> dict[str, Any]:
        return dict(
            version_id=self.version_id,
            version=self.version,
            product_name=self.product_name,
            folder_path=self.folder_path,
            product_icon=self.product_icon,
            status=self.status,
            status_color=self.status_color,
            status_icon=self.status_icon,
            author=self.author,
            author_full_name=self.author_full_name,
            created_at=self.created_at,
        )

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> PublishedVersionItem:
        return cls(**data)


class PublishedVersionsModel:
    """Versions published from workfiles, cached per folder.

    Publishing stores the rootless path of the workfile in the 'source'
    attribute of a version. Versions of all requested workfiles are found
    with a single query. Hero and inactive versions are skipped.

    Cache of a folder is filled with workfiles of its tasks as they are
    requested, a workfile is queried only once. The cache is kept until
    'reset' is called.

    Args:
        projects_model (ProjectsModel): Statuses and product type icons
            of the project.
        users_model (UsersModel): Full names of the authors.

    """

    def __init__(
        self,
        projects_model: ProjectsModel,
        users_model: UsersModel,
    ) -> None:
        self._projects_model = projects_model
        self._users_model = users_model
        self._cache: dict[
            tuple[str, str], dict[str, list[PublishedVersionItem]]
        ] = {}

    def reset(self) -> None:
        self._cache = {}

    def get_version_items(
        self,
        project_name: str,
        folder_id: str,
        rootless_paths: Iterable[str],
    ) -> dict[str, list[PublishedVersionItem]]:
        """Versions published from workfiles of a folder.

        Versions are queried from the server for workfiles that are not
        cached yet, the method should not be called from the main thread.

        Args:
            project_name (str): Project name.
            folder_id (str): Id of folder the workfiles belong to.
            rootless_paths (Iterable[str]): Rootless paths of workfiles.

        Returns:
            dict[str, list[PublishedVersionItem]]: Versions sorted by
                folder path, product name and version, by rootless path
                of the workfile they were published from. Workfiles
                without published versions are not in the output.

        """
        rootless_paths = set(rootless_paths)
        folder_cache = self._cache.setdefault((project_name, folder_id), {})
        missing_paths = rootless_paths - set(folder_cache)
        if missing_paths:
            version_items = self._query_version_items(
                project_name, missing_paths
            )
            for path in missing_paths:
                folder_cache[path] = version_items.get(path, [])
        return {
            path: folder_cache[path]
            for path in rootless_paths
            if folder_cache[path]
        }

    def _query_version_items(
        self, project_name: str, rootless_paths: set[str]
    ) -> dict[str, list[PublishedVersionItem]]:
        project_entity = self._projects_model.get_project_entity(
            project_name
        )
        statuses_by_name = {
            status["name"]: status
            for status in project_entity["statuses"]
        }
        icons_mapping = self._projects_model.get_product_type_icons_mapping(
            project_name
        )
        user_items_by_name = self._users_model.get_user_items_by_name(
            project_name
        )

        output = {}
        for version_entity in ayon_api.get_versions(
            project_name,
            hero=False,
            filters={
                "conditions": [{
                    "key": "attrib.source",
                    "operator": "in",
                    "value": list(rootless_paths),
                }],
                "operator": "and",
            },
            fields={
                "id",
                "version",
                "path",
                "author",
                "status",
                "createdAt",
                "attrib.source",
                "product.productType",
                "product.productBaseType",
            },
        ):
            # Path of version is '/<folder path>/<product name>/v<version>'
            folder_path, product_name, _ = (
                version_entity["path"].rsplit("/", 2)
            )
            product = version_entity["product"]
            status = statuses_by_name.get(version_entity["status"], {})
            author = version_entity["author"]
            user_item = user_items_by_name.get(author)
            source = version_entity["attrib"]["source"]
            output.setdefault(source, []).append(PublishedVersionItem(
                version_id=version_entity["id"],
                version=version_entity["version"],
                product_name=product_name,
                folder_path=folder_path,
                product_icon=icons_mapping.get_icon(
                    product.get("productBaseType"), product["productType"]
                ).to_data(),
                status=version_entity["status"],
                status_color=status.get("color"),
                status_icon=status.get("icon"),
                author=author,
                author_full_name=user_item.full_name if user_item else None,
                created_at=version_entity["createdAt"],
            ))

        for items in output.values():
            items.sort(key=lambda item: (
                item.folder_path, item.product_name, item.version
            ))
        return output
