"""Row data of the scene inventory table.

Rows are plain dicts as used by 'PaginatedTableModel': a column key holds
the shown value and '<key>__icon', '<key>__color', '<key>__short',
'<key>__tooltip', '<key>__dimmed' and '<key>__sort' its decoration and
sort value. Keys starting with '_' are used by the tool only.
"""
from __future__ import annotations

import collections
import json
from typing import Any, Optional

import arrow

from ayon_core.tools.browser.ui.browser_group_by import GroupByOption
from ayon_core.tools.utils.lib import format_version

OUTDATED_COLOR = "#eb1e1e"
LOCK_COLOR = "#f4f5f5"
PARTIAL_LOCK_COLOR = "#a0a0a0"
INVALID_COLOR = "#ffb4ab"
VERSION_LOCK_KEYS = {
    "version__icon", "version__icon_color", "version__tooltip"
}

GROUP_BY_NONE = "none"
GROUP_BY_REPRESENTATION = "representation"
GROUP_BY_FOLDER = "folder"
GROUP_BY_PRODUCT = "product"
GROUP_BY_PRODUCT_TYPE = "productType"
GROUP_BY_PRODUCT_GROUP = "productGroup"
GROUP_BY_STATUS = "status"

GROUP_BY_OPTIONS = [
    GroupByOption(GROUP_BY_NONE, "None", "close"),
    GroupByOption(GROUP_BY_REPRESENTATION, "Representation", "view_in_ar"),
    GroupByOption(GROUP_BY_FOLDER, "Folder", "folder"),
    GroupByOption(GROUP_BY_PRODUCT, "Product", "inventory_2"),
    GroupByOption(GROUP_BY_PRODUCT_TYPE, "Product Type", "category"),
    GroupByOption(GROUP_BY_PRODUCT_GROUP, "Product Group", "workspaces"),
    GroupByOption(GROUP_BY_STATUS, "Status", "arrow_circle_right"),
]

# Values shown on a group row, and the ids its links need, when all its
#   containers have the same value.
SHARED_KEYS = (
    "representation",
    "productName",
    "productType",
    "productTags",
    "folderPath",
    "version",
    "versionTags",
    "status",
    "author",
    "createdAt",
    "comment",
    "productGroup",
    "loader",
    "project_name",
    "activeSite",
    "remoteSite",
    "_folder_id",
    "_product_id",
    "_version_id",
    "_thumbnail_id",
    "_latest_version",
)


def _attribute_value(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value)
    return value


def _site_progress(value: float) -> str:
    return "{}%".format(max(value, 0) * 100)


def _local_time(timestamp: Optional[str]) -> str:
    if not timestamp:
        return ""
    return arrow.get(timestamp).to("local").strftime("%d-%m-%Y %H:%M:%S")


def _set_tags(
    row: dict[str, Any],
    key: str,
    tags: list[str],
    tag_colors: dict[str, str],
) -> None:
    if not tags:
        return
    row[key] = ", ".join(tags)
    row[f"{key}__chips"] = [(tag, tag_colors.get(tag, "")) for tag in tags]


def get_container_rows(controller) -> list[dict[str, Any]]:
    """Rows of all containers in the scene, one row per container."""
    items_by_project = collections.defaultdict(list)
    for container_item in controller.get_container_items():
        items_by_project[container_item.project_name].append(
            container_item
        )

    sitesync_enabled = controller.is_sitesync_enabled()
    site_icons = {}
    if sitesync_enabled:
        site_icons = {
            provider: icon_def
            for provider, icon_def in (
                controller.get_site_provider_icons().items()
            )
        }

    rows = []
    for project_name, container_items in items_by_project.items():
        repre_ids = {item.representation_id for item in container_items}
        repre_info_by_id = controller.get_representation_info_items(
            project_name, repre_ids
        )
        product_ids = {
            repre_info.product_id
            for repre_info in repre_info_by_id.values()
            if repre_info.is_valid
        }
        version_items_by_product_id = controller.get_version_items(
            project_name, product_ids
        )
        status_items_by_name = {
            status_item.name: status_item
            for status_item in controller.get_project_status_items(
                project_name
            )
        }
        icons_mapping = controller.get_product_type_icons_mapping(
            project_name
        )
        tag_colors = {
            tag_item.name: tag_item.color
            for tag_item in controller.get_project_anatomy_tags(project_name)
        }
        full_names = controller.get_user_full_names({
            repre_info.version_author
            for repre_info in repre_info_by_id.values()
            if repre_info.version_author
        })
        progress_by_id = {}
        active_site_icon = remote_site_icon = None
        if sitesync_enabled:
            progress_by_id = controller.get_representations_site_progress(
                project_name, repre_ids
            )
            sites_info = controller.get_sites_information(project_name)
            active_site_icon = site_icons.get(
                sites_info["active_site_provider"]
            )
            remote_site_icon = site_icons.get(
                sites_info["remote_site_provider"]
            )

        latest_version_by_product_id = {
            product_id: max(
                abs(version_item.version)
                for version_item in version_items_by_id.values()
            )
            for product_id, version_items_by_id in (
                version_items_by_product_id.items()
            )
            if version_items_by_id
        }
        for container_item in container_items:
            repre_info = repre_info_by_id[container_item.representation_id]
            version_item = None
            if repre_info.is_valid:
                version_item = (
                    version_items_by_product_id
                    .get(repre_info.product_id, {})
                    .get(repre_info.version_id)
                )
            row = _create_container_row(
                container_item,
                repre_info,
                version_item,
                latest_version_by_product_id.get(repre_info.product_id),
                status_items_by_name,
                icons_mapping,
                tag_colors,
                full_names,
            )
            progress = progress_by_id.get(container_item.representation_id)
            if progress is not None:
                row["activeSite"] = _site_progress(progress["active_site"])
                row["remoteSite"] = _site_progress(progress["remote_site"])
                if active_site_icon:
                    row["activeSite__icon"] = active_site_icon
                if remote_site_icon:
                    row["remoteSite__icon"] = remote_site_icon
            rows.append(row)
    return rows


def get_updatable_rows(
    container_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Containers that have a version of their own.

    A child container with the representation of its parent, e.g. a timeline
    clip of a media pool item, gets a new version with its parent.
    """
    repre_ids = {
        row["_item_id"]: row["_representation_id"] for row in container_rows
    }
    return [
        row
        for row in container_rows
        if repre_ids.get(row["_parent_item_id"]) != row["_representation_id"]
    ]


def get_outdated_item_ids(
    container_rows: list[dict[str, Any]],
) -> list[str]:
    """Ids of the containers 'Update all' updates to the latest version.

    Hero versions are kept.
    """
    return [
        row["_item_id"]
        for row in get_updatable_rows(container_rows)
        if row["_is_valid"]
        and not row["_is_latest"]
        and not row["_is_hero"]
    ]


def _create_container_row(
    container_item,
    repre_info,
    version_item,
    latest_version,
    status_items_by_name,
    icons_mapping,
    tag_colors,
    full_names,
) -> dict[str, Any]:
    label = container_item.label or container_item.object_name or ""
    row: dict[str, Any] = {
        "id": container_item.item_id,
        "label": label,
        "label__tooltip": label,
        "sceneIdentifier": container_item.object_name,
        "loader": container_item.loader_name,
        "project_name": container_item.project_name,
        "_is_container": True,
        "_item_id": container_item.item_id,
        "_parent_item_id": container_item.parent_item_id,
        "_representation_id": container_item.representation_id,
        "_version_locked": container_item.version_locked,
        "_is_valid": repre_info.is_valid,
    }
    if not repre_info.is_valid or version_item is None:
        row.update({
            "label__icon": "error",
            "label__icon_color": INVALID_COLOR,
            "label__tooltip": "Representation was not found",
            "version": "N/A",
            "outdated": "",
            "_is_valid": False,
        })
        row["text"] = " ".join(
            str(row[key])
            for key in ("label", "sceneIdentifier", "loader")
            if row[key]
        ).lower()
        return row

    icon_def = icons_mapping.get_icon(product_type=repre_info.product_type)
    folder_path = repre_info.folder_path
    row.update({
        "label__icon": icon_def.name,
        "label__icon_color": icon_def.color,
        "representation": repre_info.representation_name,
        "productName": repre_info.product_name,
        "productType": repre_info.product_type,
        "productType__icon": icon_def.name,
        "productType__icon_color": icon_def.color,
        "folderPath": folder_path,
        "productGroup": repre_info.product_group or "",
        "_folder_name": folder_path.rsplit("/", 1)[-1],
        "_folder_id": repre_info.folder_id,
        "_product_id": repre_info.product_id,
        "_version_id": repre_info.version_id,
        "_thumbnail_id": repre_info.version_thumbnail_id,
    })

    version = version_item.version
    is_outdated = not version_item.is_latest
    version_label = format_version(version)
    row.update({
        "version": version_label,
        "version__sort": abs(version) + (0.5 if version < 0 else 0),
        "outdated": "Yes" if is_outdated else "No",
        "_is_hero": version_item.is_hero,
        "_is_latest": version_item.is_latest,
    })
    tooltips = []
    if container_item.version_locked:
        row["version__icon"] = "lock"
        row["version__icon_color"] = LOCK_COLOR
        tooltips.append("Version is locked")
    if is_outdated:
        latest_label = format_version(latest_version)
        row["version__color"] = OUTDATED_COLOR
        row["_latest_version"] = latest_label
        tooltips.append(_latest_version_tooltip(latest_label))
    if tooltips:
        row["version__tooltip"] = "\n".join(tooltips)

    author = repre_info.version_author
    if author:
        full_name = full_names.get(author) or author
        row["author"] = author
        row["author__label"] = full_name
        row["author__sort"] = full_name
    created_at = repre_info.version_created_at
    if created_at:
        row["createdAt"] = created_at
        row["createdAt__tooltip"] = _local_time(created_at)
    comment = repre_info.version_attrib.get("comment")
    if comment:
        row["comment"] = " ".join(comment.split())
        row["comment__tooltip"] = comment
    _set_tags(row, "productTags", repre_info.product_tags, tag_colors)
    _set_tags(row, "versionTags", repre_info.version_tags, tag_colors)

    status_item = status_items_by_name.get(version_item.status)
    row["status"] = version_item.status
    if status_item is not None:
        row["status__color"] = status_item.color
        row["status__icon"] = status_item.icon
        row["status__short"] = status_item.short

    for scope, attrib in (
        ("product", repre_info.product_attrib),
        ("version", repre_info.version_attrib),
    ):
        for name, value in attrib.items():
            if value is not None:
                row[f"attr:{scope}:{name}"] = _attribute_value(value)

    row["text"] = " ".join(
        str(row[key])
        for key in (
            "label",
            "sceneIdentifier",
            "representation",
            "productName",
            "productType",
            "folderPath",
            "productGroup",
            "loader",
        )
        if row.get(key)
    ).lower()
    return row


def _get_group_value(
    row: dict[str, Any], group_by: str
) -> Optional[tuple[str, str, str, Optional[str]]]:
    """Group of a container row.

    Returns:
        Optional[tuple[str, str, str, Optional[str]]]: Group id, label,
            icon and icon color. None when the row is not grouped.

    """
    if not row["_is_valid"]:
        return None
    project_name = row["project_name"]
    if group_by == GROUP_BY_REPRESENTATION:
        return (
            f"{project_name}:{row['_representation_id']}",
            " / ".join((
                row["_folder_name"],
                row["productName"],
                row["representation"],
            )),
            row["productType__icon"],
            row["productType__icon_color"],
        )
    if group_by == GROUP_BY_FOLDER:
        return (
            f"{project_name}:{row['folderPath']}",
            row["folderPath"],
            "folder",
            None,
        )
    if group_by == GROUP_BY_PRODUCT:
        return (
            f"{project_name}:{row['_product_id']}",
            f"{row['_folder_name']} / {row['productName']}",
            row["productType__icon"],
            row["productType__icon_color"],
        )
    if group_by == GROUP_BY_PRODUCT_TYPE:
        return (
            row["productType"],
            row["productType"],
            row["productType__icon"],
            row["productType__icon_color"],
        )
    if group_by == GROUP_BY_PRODUCT_GROUP:
        if not row["productGroup"]:
            return None
        return (row["productGroup"], row["productGroup"], "workspaces", None)
    if group_by == GROUP_BY_STATUS:
        if not row["status"]:
            return None
        return (
            row["status"],
            row["status"],
            row.get("status__icon") or "arrow_circle_right",
            row.get("status__color"),
        )
    return None


def _latest_version_tooltip(latest_version: str) -> str:
    return f"Latest version is {latest_version}"


def _get_cell(row: dict[str, Any], key: str) -> dict[str, Any]:
    """Value of a column in a row with its decorations.

    The lock icon of the version is left out, group rows show the lock
    state of all their containers.
    """
    prefix = f"{key}__"
    return {
        cell_key: value
        for cell_key, value in row.items()
        if (cell_key == key or cell_key.startswith(prefix))
        and cell_key not in VERSION_LOCK_KEYS
    }


def _create_group_row(
    group_by: str,
    group_value: tuple[str, str, str, Optional[str]],
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    group_id, label, icon, icon_color = group_value
    row: dict[str, Any] = {
        "id": f"grp:{group_by}:{group_id}",
        "has_children": True,
        "label": label,
        "label__icon": icon,
        "count": len(children),
        "text": label.lower(),
        "outdated": (
            "Yes"
            if any(child["outdated"] == "Yes" for child in children)
            else "No"
        ),
        "_is_group": True,
    }
    if icon_color:
        row["label__icon_color"] = icon_color

    first_child = children[0]
    for key in SHARED_KEYS:
        cell = _get_cell(first_child, key)
        if cell.get(key) is None:
            continue
        if all(_get_cell(child, key) == cell for child in children[1:]):
            row.update(cell)

    if "version" not in row:
        outdated_count = sum(
            child["outdated"] == "Yes" for child in children
        )
        if outdated_count:
            row["version"] = f"{outdated_count} of {len(children)} outdated"
            row["version__short"] = f"{outdated_count}/{len(children)}"
            row["version__color"] = OUTDATED_COLOR

    tooltips = []
    locked_states = {child["_version_locked"] for child in children}
    if locked_states == {True}:
        row["version__icon"] = "lock"
        row["version__icon_color"] = LOCK_COLOR
        tooltips.append("Versions are locked")
    elif True in locked_states:
        row["version__icon"] = "lock_open"
        row["version__icon_color"] = PARTIAL_LOCK_COLOR
        tooltips.append("Some versions are locked")
    if row.get("_latest_version"):
        tooltips.append(_latest_version_tooltip(row["_latest_version"]))
    if tooltips:
        row["version__tooltip"] = "\n".join(tooltips)
    return row


def _dim_shared_values(
    group_row: dict[str, Any],
    children: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Copies of the children with the values of their group row dimmed.

    The thumbnail is shown on the group row only.
    """
    keys = [
        key
        for key in SHARED_KEYS
        if not key.startswith("_") and key in group_row
    ]
    group_cells = {key: _get_cell(group_row, key) for key in keys}
    output = []
    for child in children:
        dimmed = dict(child)
        for key in keys:
            if _get_cell(child, key) == group_cells[key]:
                dimmed[f"{key}__dimmed"] = True
        if group_row.get("_thumbnail_id"):
            dimmed.pop("_thumbnail_id", None)
        output.append(dimmed)
    return output


def _nest_containers(
    container_rows: list[dict[str, Any]],
) -> tuple[
    list[dict[str, Any]], dict[Optional[str], list[dict[str, Any]]]
]:
    """Top level container rows, and child rows by parent row id."""
    rows_by_item_id = {row["_item_id"]: row for row in container_rows}
    counts = collections.Counter(
        row["_parent_item_id"] for row in container_rows
    )
    top_rows = []
    children_by_item_id = collections.defaultdict(list)
    for row in container_rows:
        count = counts[row["_item_id"]]
        if count:
            row = {**row, "has_children": True, "count": count}
        parent_item_id = row["_parent_item_id"]
        if parent_item_id in rows_by_item_id:
            children_by_item_id[parent_item_id].append(row)
        else:
            top_rows.append(row)
    return top_rows, {
        item_id: _dim_shared_values(rows_by_item_id[item_id], children)
        for item_id, children in children_by_item_id.items()
    }


def group_rows(
    container_rows: list[dict[str, Any]],
    group_by: str,
) -> dict[Optional[str], list[dict[str, Any]]]:
    """Rows by parent row id, None is the root.

    Containers are listed under their parent container when it is in the
    scene, only the other containers are grouped. Containers without a
    value for the grouped field stay ungrouped at the root.

    """
    container_rows, output = _nest_containers(container_rows)
    if group_by == GROUP_BY_NONE:
        output[None] = container_rows
        return output

    root_rows = []
    group_values = {}
    children_by_group_id = collections.defaultdict(list)
    for row in container_rows:
        group_value = _get_group_value(row, group_by)
        if group_value is None:
            root_rows.append(row)
            continue
        group_id = group_value[0]
        group_values.setdefault(group_id, group_value)
        children_by_group_id[group_id].append(row)

    for group_id, children in children_by_group_id.items():
        group_row = _create_group_row(
            group_by, group_values[group_id], children
        )
        root_rows.append(group_row)
        output[group_row["id"]] = _dim_shared_values(group_row, children)
    output[None] = root_rows
    return output


def _sort_value(row: dict[str, Any], key: str) -> tuple:
    value = row.get(f"{key}__sort", row.get(key))
    if value is None or value == "":
        return (1, 0, 0, "")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, 0, value, "")
    return (0, 1, 0, str(value).lower())


def _sorted(
    rows: list[dict[str, Any]], key: str, descending: bool
) -> list[dict[str, Any]]:
    values = {id(row): _sort_value(row, key) for row in rows}
    rows = sorted(rows, key=lambda row: values[id(row)], reverse=descending)
    return sorted(rows, key=lambda row: values[id(row)][0])


def sort_rows(
    rows: list[dict[str, Any]],
    key: Optional[str],
    descending: bool,
) -> list[dict[str, Any]]:
    """Sort rows by a column.

    Groups are listed before ungrouped rows and rows without a value
        last, in both directions.

    """
    groups = [row for row in rows if row.get("_is_group")]
    others = [row for row in rows if not row.get("_is_group")]
    if key:
        groups = _sorted(groups, key, descending)
        others = _sorted(others, key, descending)
    return groups + others
