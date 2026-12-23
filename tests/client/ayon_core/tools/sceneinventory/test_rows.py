"""Scene inventory rows: grouping, shared group values and sorting."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ayon_core.tools.sceneinventory.models.containers import (
    ContainerItem,
    RepresentationInfo,
    VersionItem,
)
from ayon_core.tools.sceneinventory.rows import (
    GROUP_BY_FOLDER,
    GROUP_BY_NONE,
    GROUP_BY_PRODUCT_GROUP,
    GROUP_BY_PRODUCT_TYPE,
    GROUP_BY_REPRESENTATION,
    OUTDATED_COLOR,
    get_container_rows,
    get_outdated_item_ids,
    group_rows,
    sort_rows,
)

PROJECT_NAME = "test_project"
COMMENT = "First line\n  Second line"


class FakeController:
    def __init__(self, scene, representations, versions):
        self._scene = scene
        self._representations = representations
        self._versions = versions

    def get_container_items(self):
        return self._scene

    def is_sitesync_enabled(self):
        return False

    def get_representation_info_items(self, project_name, repre_ids):
        return {
            repre_id: self._representations.get(
                repre_id, RepresentationInfo.new_invalid()
            )
            for repre_id in repre_ids
        }

    def get_version_items(self, project_name, product_ids):
        output = {}
        for version_item in self._versions:
            if version_item.product_id in product_ids:
                output.setdefault(version_item.product_id, {})[
                    version_item.version_id
                ] = version_item
        return output

    def get_project_status_items(self, project_name):
        return [
            SimpleNamespace(
                name="Approved", color="#00f0b4", icon="check", short="APP"
            )
        ]

    def get_project_anatomy_tags(self, project_name):
        return [SimpleNamespace(name="hero", color="#ff0000")]

    def get_user_full_names(self, usernames):
        full_names = {"jdoe": "Jane Doe", "bot": ""}
        return {username: full_names[username] for username in usernames}

    def get_product_type_icons_mapping(self, project_name):
        return SimpleNamespace(
            get_icon=lambda product_type: SimpleNamespace(
                name=f"{product_type}_icon", color="#ffffff"
            )
        )


def _representation(
    folder, product, product_type, version_id, group="", author="jdoe"
):
    return RepresentationInfo(
        folder_id=f"{folder}_id",
        folder_path=f"/assets/{folder}",
        product_id=f"{folder}_{product}",
        product_name=product,
        product_type=product_type,
        product_type_icon=None,
        product_group=group,
        version_id=version_id,
        representation_name="abc",
        product_attrib={"productGroup": group, "tags": ["a", "b"]},
        version_attrib={"comment": COMMENT},
        product_tags=["hero", "wip"],
        version_tags=[],
        version_author=author,
        version_created_at="2026-12-18T10:00:00+00:00",
        version_thumbnail_id=f"{version_id}_thumbnail",
    )


def _container(item_id, repre_id, locked=False, parent_id=None):
    return ContainerItem(
        representation_id=repre_id,
        loader_name="AbcLoader",
        label=item_id,
        object_name=f"{item_id}_CON",
        item_id=item_id,
        project_name=PROJECT_NAME,
        version_locked=locked,
        parent_item_id=parent_id,
    )


@pytest.fixture
def container_rows():
    representations = {
        "repre_v1": _representation("hero", "modelMain", "model", "v1"),
        "repre_v2": _representation("hero", "modelMain", "model", "v2"),
        "repre_rig": _representation(
            "villain", "rigMain", "rig", "rig1", group="characters",
            author="bot",
        ),
    }
    versions = [
        VersionItem("v1", "hero_modelMain", 1, "Approved", False, False),
        VersionItem("v2", "hero_modelMain", 2, "Approved", True, True),
        VersionItem("rig1", "villain_rigMain", 1, "Approved", True, True),
    ]
    scene = [
        _container("hero_01", "repre_v1"),
        _container("hero_02", "repre_v1", locked=True),
        _container("hero_03", "repre_v2"),
        _container("villain_01", "repre_rig"),
        _container("missing_01", "repre_missing"),
    ]
    controller = FakeController(scene, representations, versions)
    return {row["id"]: row for row in get_container_rows(controller)}


def test_container_rows(container_rows):
    outdated = container_rows["hero_01"]
    assert outdated["label"] == outdated["label__tooltip"] == "hero_01"
    assert outdated["sceneIdentifier"] == "hero_01_CON"
    assert "hero_01_con" in outdated["text"]
    assert outdated["productName"] == "modelMain"
    assert outdated["folderPath"] == "/assets/hero"
    assert outdated["version"] == "v001"
    assert outdated["_latest_version"] == "v002"
    assert outdated["version__tooltip"] == "Latest version is v002"
    assert outdated["version__color"] == OUTDATED_COLOR
    assert outdated["outdated"] == "Yes"
    assert outdated["status__short"] == "APP"
    assert outdated["attr:product:tags"] == "a, b"
    assert outdated["author"] == "jdoe"
    assert outdated["author__label"] == "Jane Doe"
    assert outdated["createdAt"] == "2026-12-18T10:00:00+00:00"
    assert outdated["createdAt__tooltip"].startswith("18-12-2026")
    assert outdated["comment"] == "First line Second line"
    assert outdated["comment__tooltip"] == COMMENT
    assert outdated["productTags"] == "hero, wip"
    assert outdated["productTags__chips"] == [
        ("hero", "#ff0000"), ("wip", "")
    ]
    assert "versionTags" not in outdated
    assert outdated["project_name"] == PROJECT_NAME
    assert outdated["_folder_id"] == "hero_id"
    assert outdated["_version_id"] == "v1"
    assert outdated["_thumbnail_id"] == "v1_thumbnail"

    # Users without a full name show their login
    assert container_rows["villain_01"]["author__label"] == "bot"

    locked = container_rows["hero_02"]
    assert locked["version__icon"] == "lock"
    assert locked["version__tooltip"] == (
        "Version is locked\nLatest version is v002"
    )

    latest = container_rows["hero_03"]
    assert latest["outdated"] == "No"
    assert latest["version"] == "v002"
    assert "_latest_version" not in latest
    assert "version__color" not in latest
    assert "version__tooltip" not in latest

    missing = container_rows["missing_01"]
    assert missing["_is_valid"] is False
    assert missing["label__icon"] == "error"
    assert missing["version"] == "N/A"


def test_group_by_representation(container_rows):
    rows_by_parent_id = group_rows(
        list(container_rows.values()), GROUP_BY_REPRESENTATION
    )
    root_rows = {row["id"]: row for row in rows_by_parent_id[None]}

    # Containers of a missing representation stay ungrouped
    assert "missing_01" in root_rows

    group_id = f"grp:representation:{PROJECT_NAME}:repre_v1"
    group = root_rows[group_id]
    assert group["label"] == "hero / modelMain / abc"
    assert group["count"] == 2
    assert group["outdated"] == "Yes"
    assert group["version"] == "v001"
    assert group["_latest_version"] == "v002"
    assert group["version__color"] == OUTDATED_COLOR
    # Only one of the two containers is locked
    assert group["version__icon"] == "lock_open"
    assert group["version__tooltip"] == (
        "Some versions are locked\nLatest version is v002"
    )
    # Ids for the folder and product links
    assert group["project_name"] == PROJECT_NAME
    assert group["_folder_id"] == "hero_id"
    assert group["_product_id"] == "hero_modelMain"
    assert group["_thumbnail_id"] == "v1_thumbnail"
    children = rows_by_parent_id[group_id]
    assert [row["id"] for row in children] == ["hero_01", "hero_02"]
    # Values shown on the group row are dimmed on its containers
    for child in children:
        assert child["productName__dimmed"] is True
        assert child["version__dimmed"] is True
        assert "label__dimmed" not in child
        assert "_thumbnail_id" not in child
    # The rows of the containers are not changed
    assert "version__dimmed" not in container_rows["hero_01"]
    assert container_rows["hero_01"]["_thumbnail_id"] == "v1_thumbnail"


def test_group_shows_only_shared_values(container_rows):
    rows_by_parent_id = group_rows(
        list(container_rows.values()), GROUP_BY_FOLDER
    )
    group = next(
        row for row in rows_by_parent_id[None]
        if row["id"] == f"grp:folder:{PROJECT_NAME}:/assets/hero"
    )
    assert group["count"] == 3
    assert group["productName"] == "modelMain"
    # The containers are of different versions
    assert group["version"] == "2 of 3 outdated"
    assert group["version__short"] == "2/3"
    assert group["version__color"] == OUTDATED_COLOR
    assert "_latest_version" not in group
    assert "_thumbnail_id" not in group
    for child in rows_by_parent_id[group["id"]]:
        assert child["productName__dimmed"] is True
        assert "version__dimmed" not in child
        assert child["_thumbnail_id"]


def test_group_shows_value_only_with_shared_decorations(container_rows):
    first = container_rows["hero_01"]
    second = dict(container_rows["hero_03"], status__color="#000000")
    for rows in ([first, second], [second, first]):
        group = group_rows(rows, GROUP_BY_FOLDER)[None][0]
        # Same status name with another color, e.g. of another project
        assert "status" not in group
        assert "status__color" not in group


def test_rows_without_group_value_stay_at_root(container_rows):
    rows_by_parent_id = group_rows(
        list(container_rows.values()), GROUP_BY_PRODUCT_GROUP
    )
    root_ids = {row["id"] for row in rows_by_parent_id[None]}
    assert root_ids == {
        "grp:productGroup:characters",
        "hero_01",
        "hero_02",
        "hero_03",
        "missing_01",
    }


def test_group_by_none(container_rows):
    rows_by_parent_id = group_rows(
        list(container_rows.values()), GROUP_BY_NONE
    )
    assert list(rows_by_parent_id) == [None]
    assert len(rows_by_parent_id[None]) == len(container_rows)


@pytest.mark.parametrize("descending", [False, True])
def test_sort_groups_first_and_empty_values_last(container_rows, descending):
    rows = group_rows(
        list(container_rows.values()), GROUP_BY_REPRESENTATION
    )[None]

    sorted_ids = [row["id"] for row in sort_rows(rows, "count", descending)]
    biggest_group = f"grp:representation:{PROJECT_NAME}:repre_v1"
    assert sorted_ids.index(biggest_group) == (0 if descending else 2)
    assert sorted_ids[3:] == ["missing_01"]

    sorted_rows = sort_rows(
        list(container_rows.values()), "productGroup", descending
    )
    assert sorted_rows[0]["id"] == "villain_01"
    assert sorted_rows[-1]["id"] == "missing_01"


def test_outdated_item_ids_skip_latest_and_missing(container_rows):
    assert sorted(
        get_outdated_item_ids(list(container_rows.values()))
    ) == ["hero_01", "hero_02"]


def test_containers_are_listed_under_their_parent():
    representations = {
        "repre_v1": _representation("hero", "modelMain", "model", "v1"),
        "repre_rig": _representation("villain", "rigMain", "rig", "rig1"),
    }
    versions = [
        VersionItem("v1", "hero_modelMain", 1, "Approved", True, True),
        VersionItem("rig1", "villain_rigMain", 1, "Approved", True, True),
    ]
    scene = [
        _container("use_01", "repre_v1", parent_id="hero"),
        _container("hero", "repre_v1"),
        _container("rig", "repre_rig", parent_id="hero"),
        _container("rig_use", "repre_rig", parent_id="rig"),
        _container("orphan", "repre_rig", parent_id="not_in_scene"),
    ]
    rows = get_container_rows(
        FakeController(scene, representations, versions)
    )

    ungrouped = group_rows(rows, GROUP_BY_NONE)
    assert {
        parent_id: [row["id"] for row in children]
        for parent_id, children in ungrouped.items()
    } == {
        None: ["hero", "orphan"],
        "hero": ["use_01", "rig"],
        "rig": ["rig_use"],
    }
    hero = ungrouped[None][0]
    assert (hero["has_children"], hero["count"]) == (True, 2)
    use, rig = ungrouped["hero"]
    assert use["version__dimmed"] is True
    assert "productName__dimmed" not in rig
    assert rig["count"] == 1

    # A child stays under its parent, only the parent is grouped
    grouped = group_rows(rows, GROUP_BY_PRODUCT_TYPE)
    assert {
        row["label"]: [child["id"] for child in grouped[row["id"]]]
        for row in grouped[None]
    } == {"model": ["hero"], "rig": ["orphan"]}
    assert [row["id"] for row in grouped["hero"]] == ["use_01", "rig"]


def test_outdated_item_ids_skip_uses_of_their_parent():
    representations = {
        "repre_v1": _representation("hero", "modelMain", "model", "v1"),
        "repre_rig": _representation("villain", "rigMain", "rig", "rig1"),
    }
    versions = [
        VersionItem("v1", "hero_modelMain", 1, "Approved", False, False),
        VersionItem("v2", "hero_modelMain", 2, "Approved", True, True),
        VersionItem("rig1", "villain_rigMain", 1, "Approved", False, False),
        VersionItem("rig2", "villain_rigMain", 2, "Approved", True, True),
    ]
    scene = [
        _container("hero", "repre_v1"),
        _container("hero_use", "repre_v1", parent_id="hero"),
        _container("rig", "repre_rig", parent_id="hero"),
    ]
    rows = get_container_rows(
        FakeController(scene, representations, versions)
    )
    assert get_outdated_item_ids(rows) == ["hero", "rig"]
